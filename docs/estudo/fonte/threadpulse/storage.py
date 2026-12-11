"""Persistência em SQLite: deduplicação entre execuções e histórico de runs."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import Post

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    instance_id  TEXT NOT NULL,
    post_id      TEXT NOT NULL,
    source       TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('notified', 'rejected')),
    score        REAL,
    reason       TEXT,
    title        TEXT,
    url          TEXT,
    created_at   TEXT,
    processed_at TEXT NOT NULL,
    PRIMARY KEY (instance_id, post_id)
);
CREATE INDEX IF NOT EXISTS idx_posts_processed ON posts (processed_at);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    dry_run     INTEGER NOT NULL,
    fetched     INTEGER NOT NULL,
    new         INTEGER NOT NULL,
    matched     INTEGER NOT NULL,
    sent        INTEGER NOT NULL,
    errors      INTEGER NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """Banco de posts já processados.

    * ``notified`` — virou alerta; nunca será reenviado.
    * ``rejected`` — avaliado e descartado; não é reavaliado (economiza CPU e log).

    Posts cujo envio ao Discord falhou **não** são gravados, então a próxima execução
    tenta de novo (desde que o post ainda esteja dentro de ``max_age_hours``).

    Com ``readonly=True`` (dry-run) nada é escrito, e se o arquivo ainda não existe
    usamos um banco em memória para não criar ``data/`` à toa.
    """

    def __init__(self, path: str | Path, readonly: bool = False) -> None:
        self.path = Path(path)
        self.readonly = readonly
        if readonly and not self.path.exists():
            self.conn = sqlite3.connect(":memory:")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self._migrate()

    # -- ciclo de vida ------------------------------------------------------
    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            self.conn.executescript(_SCHEMA)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- deduplicação -------------------------------------------------------
    def is_seen(self, instance_id: str, post_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM posts WHERE instance_id = ? AND post_id = ?", (instance_id, post_id)
        ).fetchone()
        return row is not None

    def record(
        self,
        instance_id: str,
        post: Post,
        status: str,
        score: float | None = None,
        reason: str | None = None,
    ) -> None:
        if self.readonly:
            return
        self.conn.execute(
            """
            INSERT INTO posts (instance_id, post_id, source, status, score, reason,
                               title, url, created_at, processed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (instance_id, post_id) DO UPDATE SET
                status = excluded.status, score = excluded.score, reason = excluded.reason,
                processed_at = excluded.processed_at
            WHERE posts.status != 'notified'
            """,
            (
                instance_id,
                post.id,
                post.source,
                status,
                score,
                reason,
                post.display_title[:300],
                post.url,
                post.created_at.isoformat(timespec="seconds"),
                _now(),
            ),
        )
        self.conn.commit()

    # -- manutenção ---------------------------------------------------------
    def prune(self, retention_days: int) -> int:
        """Apaga registros antigos para manter o banco pequeno (importante no cache do Actions)."""
        if self.readonly or retention_days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat(timespec="seconds")
        removed = self.conn.execute("DELETE FROM posts WHERE processed_at < ?", (cutoff,)).rowcount
        self.conn.execute("DELETE FROM runs WHERE finished_at < ?", (cutoff,))
        self.conn.commit()
        if removed:
            log.debug("Retenção: %d registros antigos removidos", removed)
        return removed

    def record_run(self, started_at: str, dry_run: bool, totals: dict[str, int]) -> None:
        if self.readonly:
            return
        self.conn.execute(
            """INSERT INTO runs (started_at, finished_at, dry_run, fetched, new, matched, sent, errors)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                started_at,
                _now(),
                int(dry_run),
                totals.get("fetched", 0),
                totals.get("new", 0),
                totals.get("matched", 0),
                totals.get("sent", 0),
                totals.get("errors", 0),
            ),
        )
        self.conn.commit()

    def stats(self, last_runs: int = 10) -> dict[str, Any]:
        per_instance = [
            dict(row)
            for row in self.conn.execute(
                """SELECT instance_id, source, status, COUNT(*) AS total
                   FROM posts GROUP BY instance_id, source, status ORDER BY instance_id, source, status"""
            )
        ]
        recent_alerts = [
            dict(row)
            for row in self.conn.execute(
                """SELECT instance_id, score, title, url, processed_at FROM posts
                   WHERE status = 'notified' ORDER BY processed_at DESC LIMIT 10"""
            )
        ]
        runs = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (last_runs,))
        ]
        return {"per_instance": per_instance, "recent_alerts": recent_alerts, "runs": runs}
