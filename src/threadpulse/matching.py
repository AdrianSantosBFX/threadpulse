"""Motor de triagem por intenção.

Um post só vira alerta se passar por TODAS as camadas:

1. **Portões rápidos** — idade máxima, autor bloqueado, NSFW, reply, flair negativa.
2. **Lista negativa** — qualquer termo negativo descarta na hora (vaga CLT, "for free"...).
3. **Guarda de idioma** — opcional, evita post em EN caindo na instância PT-BR.
4. **must_match** — cada grupo (ex.: "perfil") precisa de pelo menos um termo.
5. **Intenção** — ao menos ``min_intent_hits`` termos de dor/necessidade.
6. **Pontuação** — perfil + intenção + sinais de pedido de ajuda − penalidades ≥ ``min_score``.

Sintaxe dos termos (sempre sem diferenciar maiúsculas nem acentos):

=====================  ======================================================
``site pessoal``       palavra/frase inteira (não casa ``website`` com ``site``)
``stream*``            parcial: streamer, streaming, streams...
``*bot*``              contém: chatbot, bots, robotica...
``configurar ... servidor``  até N palavras entre as partes (``max_gap_words``)
``re:<regex>``         regex Python aplicada ao texto já normalizado
=====================  ======================================================
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .models import Post
from .textutils import guess_language, normalize

GAP = "..."
_SEP = r"[\s\-_]+"


class TermSyntaxError(ValueError):
    """Termo de palavra-chave inválido na configuração."""


def _token_regex(token: str) -> str:
    return r"\w*".join(re.escape(piece) for piece in token.split("*"))


def _phrase_regex(phrase: str) -> str:
    tokens = [t for t in re.split(_SEP, phrase) if t]
    if not tokens:
        raise TermSyntaxError(f"trecho vazio em {phrase!r}")
    return _SEP.join(_token_regex(t) for t in tokens)


def compile_term(raw: str, max_gap: int = 3) -> re.Pattern[str]:
    """Compila um termo da config numa regex aplicada ao texto normalizado."""
    if not isinstance(raw, str) or not raw.strip():
        raise TermSyntaxError("termo vazio")
    raw = raw.strip()
    if raw[:3].lower() == "re:":
        expr = raw[3:].strip()
        try:
            return re.compile(expr)
        except re.error as exc:
            raise TermSyntaxError(f"regex inválida {expr!r}: {exc}") from exc

    norm = normalize(raw)
    segments = [s.strip() for s in norm.split(GAP)]
    if any(not s for s in segments):
        raise TermSyntaxError(f"uso inválido de '...' em {raw!r}")
    gap = rf"(?:\W+\w+){{0,{max_gap}}}\W+"
    body = gap.join(_phrase_regex(s) for s in segments)
    wordish = lambda ch: ch.isalnum() or ch in "*_"  # noqa: E731
    left = r"(?<!\w)" if wordish(norm[0]) else ""
    right = r"(?!\w)" if wordish(norm[-1]) else ""
    return re.compile(left + body + right)


@dataclass(frozen=True)
class Term:
    raw: str
    pattern: re.Pattern[str]
    weight: float = 1.0

    @classmethod
    def parse(cls, raw: str, weight: float = 1.0, max_gap: int = 3) -> "Term":
        return cls(raw=raw.strip(), pattern=compile_term(raw, max_gap), weight=float(weight))


@dataclass(frozen=True)
class KeywordGroup:
    name: str
    terms: tuple[Term, ...]
    weight: float = 1.0


@dataclass(frozen=True)
class Rules:
    max_age_hours: float = 12.0
    min_score: float = 5.0
    title_weight: float = 1.5
    min_intent_hits: int = 1
    max_hits_per_group: int = 3
    signal_cap: float = 3.0
    skip_nsfw: bool = True
    skip_replies: bool = True
    language_guard: bool = True
    must_match: tuple[KeywordGroup, ...] = ()
    intent: tuple[Term, ...] = ()
    signals: tuple[Term, ...] = ()
    penalties: tuple[Term, ...] = ()
    negatives: tuple[Term, ...] = ()
    blocked_authors: frozenset[str] = frozenset()
    negative_flairs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Hit:
    term: str
    weight: float
    in_title: bool
    points: float


@dataclass
class MatchResult:
    accepted: bool
    score: float
    min_score: float
    rejections: list[str] = field(default_factory=list)
    too_old: bool = False
    groups: dict[str, list[Hit]] = field(default_factory=dict)
    intent: list[Hit] = field(default_factory=list)
    signals: list[Hit] = field(default_factory=list)
    penalties: list[Hit] = field(default_factory=list)
    negatives: list[str] = field(default_factory=list)
    language: str | None = None

    @property
    def rejected_by(self) -> str | None:
        return self.rejections[0] if self.rejections else None

    @property
    def tier(self) -> str:
        """``high`` / ``medium`` / ``base`` — usado no embed e na cor."""
        if self.score >= self.min_score * 2:
            return "high"
        if self.score >= self.min_score * 1.4:
            return "medium"
        return "base"

    def reason_lines(self, labels: dict[str, str]) -> list[str]:
        lines = [f"{name}: {', '.join(h.term for h in hits)}" for name, hits in self.groups.items() if hits]
        for key, hits, sign in (
            ("intent", self.intent, "+"),
            ("signals", self.signals, "+"),
            ("penalties", self.penalties, "−"),
        ):
            if hits:
                terms = ", ".join(f"{h.term} ({sign}{_fmt(h.points)})" for h in hits)
                lines.append(f"{labels.get(key, key)}: {terms}")
        return lines


def _fmt(value: float) -> str:
    return f"{value:g}"


class RuleEngine:
    """Aplica um conjunto de :class:`Rules` a posts. Sem estado; pode ser reutilizado."""

    def __init__(self, rules: Rules, language: str | None = None) -> None:
        self.rules = rules
        self.language = language if rules.language_guard else None

    def evaluate(self, post: Post, now: datetime | None = None) -> MatchResult:
        r = self.rules
        now = now or datetime.now(timezone.utc)
        title = normalize(post.title)
        body = normalize(post.body)
        full = f"{title} \n {body}" if title else body
        rejections: list[str] = []

        # 1. Portões rápidos
        age = now - post.created_at
        too_old = age > timedelta(hours=r.max_age_hours)
        if too_old:
            rejections.append(f"antigo ({age.total_seconds() / 3600:.1f} h > {r.max_age_hours:g} h)")
        if post.author and post.author.casefold() in r.blocked_authors:
            rejections.append(f"autor bloqueado ({post.author})")
        if r.skip_nsfw and post.nsfw:
            rejections.append("conteúdo NSFW")
        if r.skip_replies and post.is_reply:
            rejections.append("é uma resposta (reply), não um post novo")
        if post.flair and normalize(post.flair) in r.negative_flairs:
            rejections.append(f"flair negativa ({post.flair})")

        # 2. Lista negativa
        negatives = [t.raw for t in r.negatives if t.pattern.search(full)]
        if negatives:
            rejections.append(f"lista negativa: {', '.join(negatives[:3])}")

        # 3. Guarda de idioma
        language = None
        if self.language:
            language = guess_language(full) or _language_from_tags(post.langs)
            if language and language != self.language:
                rejections.append(f"idioma parece '{language}', instância é '{self.language}'")

        # 4. must_match
        score = 0.0
        groups: dict[str, list[Hit]] = {}
        for group in r.must_match:
            hits = self._hits(group.terms, title, full, weight=group.weight)[: r.max_hits_per_group]
            groups[group.name] = hits
            if not hits:
                rejections.append(f"nenhum termo do grupo '{group.name}'")
            score += sum(h.points for h in hits)

        # 5. Intenção
        intent = self._hits(r.intent, title, full)
        if len(intent) < r.min_intent_hits:
            rejections.append(f"intenção insuficiente ({len(intent)}/{r.min_intent_hits})")
        score += sum(h.points for h in intent)

        # 6. Sinais e penalidades
        signals = self._hits(r.signals, title, full)
        score += min(sum(h.points for h in signals), r.signal_cap)
        penalties = self._hits(r.penalties, title, full)
        score -= sum(h.points for h in penalties)
        score = round(score, 2)
        if score < r.min_score:
            rejections.append(f"pontuação {_fmt(score)} < mínimo {_fmt(r.min_score)}")

        return MatchResult(
            accepted=not rejections,
            score=score,
            min_score=r.min_score,
            rejections=rejections,
            too_old=too_old,
            groups=groups,
            intent=intent,
            signals=signals,
            penalties=penalties,
            negatives=negatives,
            language=language,
        )

    def _hits(
        self, terms: tuple[Term, ...], title: str, full: str, weight: float | None = None
    ) -> list[Hit]:
        """Termos encontrados, sem contar duas vezes o mesmo trecho.

        Se ``"alternativa ao linktree"`` (peso 4) e ``"linktree"`` (peso 2) casam no
        mesmo lugar, só o termo mais forte pontua.
        """
        found = []
        for term in terms:
            match = term.pattern.search(full)
            if not match:
                continue
            w = term.weight if weight is None else weight
            in_title = bool(title) and term.pattern.search(title) is not None
            found.append((w, match.span(), term, in_title))
        found.sort(key=lambda item: (-item[0], -(item[1][1] - item[1][0])))

        taken: list[tuple[int, int]] = []
        hits: list[Hit] = []
        for w, (start, end), term, in_title in found:
            if any(start >= s and end <= e for s, e in taken):
                continue
            taken.append((start, end))
            points = w * (self.rules.title_weight if in_title else 1.0)
            hits.append(Hit(term.raw, w, in_title, round(points, 2)))
        return hits


def _language_from_tags(langs: tuple[str, ...]) -> str | None:
    bases = {lang.split("-")[0].lower() for lang in langs if lang}
    return bases.pop() if len(bases) == 1 else None
