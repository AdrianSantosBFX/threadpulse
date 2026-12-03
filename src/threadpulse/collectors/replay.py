"""Coletor de replay: lê posts de um arquivo JSON local.

Serve para demonstrar e calibrar regras sem credenciais nem rede::

    threadpulse run --dry-run --replay examples/sample_posts.json

Formato: lista de objetos com ``title``, ``body`` e, opcionalmente, ``id``, ``origin``,
``url``, ``author``, ``age_minutes`` (relativo a agora) ou ``created_at`` (ISO),
``metrics``, ``is_reply``, ``nsfw``, ``langs`` e ``instances`` (lista de ids para
restringir a quais instâncias o post é entregue).
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..models import Post
from ..textutils import parse_iso
from .base import CollectResult, Collector, utcnow

if TYPE_CHECKING:
    from ..config import InstanceConfig


class ReplayCollector(Collector):
    name = "replay"

    def __init__(self, path: str | Path, clock=utcnow) -> None:  # noqa: ANN001
        self.clock = clock
        self.settings = {"enabled": True}
        self.path = Path(path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(f"{self.path}: esperado uma lista JSON de posts")
        self.items: list[dict[str, Any]] = data

    def collect(self, instance: "InstanceConfig") -> CollectResult:
        now = self.clock()
        result = CollectResult()
        for i, item in enumerate(self.items):
            allowed = item.get("instances")
            if allowed and instance.id not in allowed:
                continue
            created = parse_iso(item.get("created_at")) or now - timedelta(minutes=float(item.get("age_minutes", 30)))
            result.posts.append(
                Post(
                    id=f"replay:{item.get('id', i)}",
                    source="replay",
                    origin=item.get("origin", "replay"),
                    title=item.get("title", ""),
                    body=item.get("body", ""),
                    url=item.get("url", f"https://example.com/replay/{i}"),
                    created_at=created,
                    author=item.get("author"),
                    author_url=item.get("author_url"),
                    metrics=item.get("metrics", {}),
                    flair=item.get("flair"),
                    nsfw=bool(item.get("nsfw", False)),
                    is_reply=bool(item.get("is_reply", False)),
                    langs=tuple(item.get("langs", ())),
                )
            )
        return result
