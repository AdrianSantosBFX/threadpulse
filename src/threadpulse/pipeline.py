"""Orquestra uma execução: coletar → deduplicar → avaliar → priorizar → notificar → gravar."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from .collectors import Collector
from .config import AppConfig, InstanceConfig
from .matching import MatchResult, RuleEngine
from .models import Post
from .notifiers import Alert, Notifier, NotifierDisabled
from .storage import Store

log = logging.getLogger(__name__)

NotifierFactory = Callable[[InstanceConfig], Notifier]


@dataclass
class InstanceStats:
    fetched: int = 0
    new: int = 0
    matched: int = 0
    sent: int = 0
    failed: int = 0
    deferred: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class RunStats:
    started_at: str
    dry_run: bool
    instances: dict[str, InstanceStats] = field(default_factory=dict)

    @property
    def totals(self) -> dict[str, int]:
        keys = ("fetched", "new", "matched", "sent", "failed", "deferred")
        totals = {k: sum(getattr(s, k) for s in self.instances.values()) for k in keys}
        totals["errors"] = sum(len(s.errors) for s in self.instances.values())
        return totals

    @property
    def collection_failed(self) -> bool:
        """Nada coletado e só erros — sinal de bloqueio/credencial, útil como código de saída."""
        t = self.totals
        return t["fetched"] == 0 and t["errors"] > 0


class Pipeline:
    def __init__(
        self,
        config: AppConfig,
        collectors: dict[str, Collector],
        store: Store,
        notifier_factory: NotifierFactory,
        *,
        dry_run: bool = False,
        ignore_seen: bool = False,
        max_alerts: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self.collectors = collectors
        self.store = store
        self.notifier_factory = notifier_factory
        self.dry_run = dry_run
        self.ignore_seen = ignore_seen
        self.max_alerts = max_alerts or config.discord.max_alerts_per_run
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._engines = {
            inst.id: RuleEngine(inst.rules, inst.language) for inst in config.instances
        }

    def run(self, only: set[str] | None = None) -> RunStats:
        stats = RunStats(started_at=self.clock().isoformat(timespec="seconds"), dry_run=self.dry_run)
        for instance in self.config.instances:
            if not instance.enabled or (only and instance.id not in only):
                continue
            stats.instances[instance.id] = self._run_instance(instance)

        if not self.dry_run:
            self.store.prune(self.config.storage.retention_days)
            self.store.record_run(stats.started_at, self.dry_run, stats.totals)
        return stats

    # -- por instância ---------------------------------------------------------
    def _run_instance(self, instance: InstanceConfig) -> InstanceStats:
        st = InstanceStats()
        posts = self._collect(instance, st)
        now = self.clock()

        candidates: list[tuple[Post, MatchResult]] = []
        for post in sorted(posts, key=lambda p: p.created_at):
            if not self.ignore_seen and self.store.is_seen(instance.id, post.id):
                continue
            st.new += 1
            result = self._engines[instance.id].evaluate(post, now)
            if result.accepted:
                candidates.append((post, result))
                continue
            log.debug("[%s] descartado (%s): %s", instance.id, result.rejected_by, post.display_title[:80])
            # Posts velhos não são gravados: somem sozinhos da janela das fontes.
            if not result.too_old:
                self.store.record(instance.id, post, "rejected", result.score, result.rejected_by)

        st.matched = len(candidates)
        candidates.sort(key=lambda c: (-c[1].score, c[0].created_at))
        if len(candidates) > self.max_alerts:
            st.deferred = len(candidates) - self.max_alerts
            log.warning(
                "[%s] %d alertas acima do limite de %d por execução; ficam para a próxima",
                instance.id, st.deferred, self.max_alerts,
            )
            candidates = candidates[: self.max_alerts]

        if candidates:
            self._deliver(instance, candidates, st)
        log.info(
            "[%s] coletados=%d novos=%d relevantes=%d enviados=%d falhas=%d",
            instance.id, st.fetched, st.new, st.matched, st.sent, st.failed,
        )
        return st

    def _collect(self, instance: InstanceConfig, st: InstanceStats) -> list[Post]:
        unique: dict[str, Post] = {}
        for name in instance.sources:
            collector = self.collectors.get(name)
            if collector is None:
                continue
            try:
                result = collector.collect(instance)
            except Exception as exc:  # um coletor com bug não derruba os outros
                log.exception("[%s] coletor %s falhou", instance.id, name)
                st.errors.append(f"{name}: {exc}")
                continue
            st.errors.extend(result.errors)
            for post in result.posts:
                unique.setdefault(post.id, post)
        # Coletor "replay" (CLI --replay) atende qualquer instância.
        if "replay" in self.collectors and "replay" not in instance.sources:
            result = self.collectors["replay"].collect(instance)
            for post in result.posts:
                unique.setdefault(post.id, post)
        st.fetched = len(unique)
        return list(unique.values())

    def _deliver(self, instance: InstanceConfig, candidates: list[tuple[Post, MatchResult]], st: InstanceStats) -> None:
        try:
            notifier = self.notifier_factory(instance)
        except NotifierDisabled as exc:
            st.errors.append(str(exc))
            st.failed += len(candidates)
            log.error("%s", exc)
            return

        for post, result in candidates:
            try:
                ok = notifier.send(Alert(instance, post, result))
            except NotifierDisabled as exc:
                st.errors.append(str(exc))
                log.error("%s", exc)
                st.failed += len(candidates) - st.sent - st.failed
                return
            if ok:
                st.sent += 1
                self.store.record(instance.id, post, "notified", result.score, None)
            else:
                st.failed += 1  # não grava: tenta de novo na próxima execução
