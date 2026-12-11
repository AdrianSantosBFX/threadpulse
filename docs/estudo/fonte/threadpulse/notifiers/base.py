"""Contrato dos notificadores."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from ..models import Post

if TYPE_CHECKING:
    from ..config import InstanceConfig
    from ..matching import MatchResult


class NotifierDisabled(Exception):
    """Erro definitivo (ex.: webhook apagado). O pipeline para de enviar nesta instância."""


@dataclass(frozen=True)
class Alert:
    instance: "InstanceConfig"
    post: Post
    result: "MatchResult"

    def age(self, now: datetime | None = None):  # noqa: ANN201
        return (now or datetime.now(timezone.utc)) - self.post.created_at


class Notifier(ABC):
    @abstractmethod
    def send(self, alert: Alert) -> bool:
        """Entrega o alerta. ``True`` = entregue; ``False`` = falha temporária (tenta na próxima execução)."""
