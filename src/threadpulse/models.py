"""Modelos de dados compartilhados entre coletores, motor de regras e notificadores."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Post:
    """Um post normalizado, independente da rede de origem.

    ``id`` é globalmente único e prefixado pela fonte
    (ex.: ``bluesky:at://did:plc:.../app.bsky.feed.post/3k...`` ou ``reddit:t3_abc123``),
    o que permite deduplicar posts de várias redes na mesma tabela SQLite.
    """

    id: str
    source: str
    origin: str
    title: str
    body: str
    url: str
    created_at: datetime  # sempre timezone-aware (UTC)
    author: str | None = None
    author_url: str | None = None
    metrics: dict[str, int] = field(default_factory=dict)
    flair: str | None = None
    nsfw: bool = False
    is_reply: bool = False
    langs: tuple[str, ...] = ()

    @property
    def display_title(self) -> str:
        """Título para exibição. Redes sem título (Bluesky) usam a primeira linha do texto."""
        if self.title.strip():
            return self.title.strip()
        first = next((line.strip() for line in self.body.splitlines() if line.strip()), "")
        if len(first) > 120:
            first = first[:119].rstrip() + "…"
        return first or "(sem texto)"
