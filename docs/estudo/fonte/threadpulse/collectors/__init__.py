"""Registro de coletores disponíveis."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..http import HttpClient
from .base import CollectResult, Collector, SettingsError
from .bluesky import BlueskyCollector
from .reddit import RedditCollector
from .replay import ReplayCollector

if TYPE_CHECKING:
    from ..config import AppConfig

log = logging.getLogger(__name__)

REGISTRY: dict[str, type[Collector]] = {
    BlueskyCollector.name: BlueskyCollector,
    RedditCollector.name: RedditCollector,
}


def build_collectors(config: "AppConfig", http: HttpClient) -> dict[str, Collector]:
    """Instancia os coletores com ``enabled: true`` em ``collectors:``."""
    built: dict[str, Collector] = {}
    for name, settings in config.collectors.items():
        if settings.get("enabled"):
            built[name] = REGISTRY[name](http, settings)
    log.debug("Coletores ativos: %s", ", ".join(built) or "nenhum")
    return built


__all__ = [
    "REGISTRY",
    "BlueskyCollector",
    "CollectResult",
    "Collector",
    "RedditCollector",
    "ReplayCollector",
    "SettingsError",
    "build_collectors",
]
