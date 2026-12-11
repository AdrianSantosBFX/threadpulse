"""Contrato comum dos coletores.

Para adicionar uma rede nova (Mastodon, Lemmy, Hacker News...), crie uma subclasse
de :class:`Collector`, defina ``name``, ``SETTINGS_DEFAULTS``/``SOURCE_DEFAULTS``,
implemente ``validate_settings``/``validate_source``/``collect`` e registre a classe
em ``collectors/__init__.py``. Motor de regras, deduplicação e Discord não mudam.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, ClassVar

from ..http import HttpClient
from ..models import Post

if TYPE_CHECKING:  # evita import circular com config.py
    from ..config import InstanceConfig


class SettingsError(ValueError):
    """Valor inválido em ``collectors.<nome>`` ou ``instances[].sources.<nome>``."""


@dataclass
class CollectResult:
    posts: list[Post] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Collector(ABC):
    name: ClassVar[str]
    SETTINGS_DEFAULTS: ClassVar[dict[str, Any]] = {"enabled": True}
    SOURCE_DEFAULTS: ClassVar[dict[str, Any]] = {}

    def __init__(
        self, http: HttpClient, settings: dict[str, Any], clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.http = http
        self.settings = {**self.SETTINGS_DEFAULTS, **settings}
        self.clock = clock

    @classmethod
    def validate_settings(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """Valida e completa ``collectors.<nome>``. Levanta :class:`SettingsError`."""
        return {**cls.SETTINGS_DEFAULTS, **raw}

    @classmethod
    def validate_source(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """Valida e completa ``instances[].sources.<nome>``. Levanta :class:`SettingsError`."""
        return {**cls.SOURCE_DEFAULTS, **raw}

    @abstractmethod
    def collect(self, instance: "InstanceConfig") -> CollectResult:
        """Busca posts recentes para uma instância. Nunca levanta por falha de rede:
        devolve o que conseguiu e lista os erros em ``CollectResult.errors``."""


# -- helpers de validação ------------------------------------------------------
def unknown_keys(raw: dict[str, Any], allowed: dict[str, Any]) -> list[str]:
    return sorted(set(raw) - set(allowed))


def as_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise SettingsError(f"'{field_name}' deve ser uma lista de textos não vazios")
    return [v.strip() for v in value]


def as_int(value: Any, field_name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise SettingsError(f"'{field_name}' deve ser um inteiro entre {lo} e {hi}")
    return value


def as_float(value: Any, field_name: str, lo: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < lo:
        raise SettingsError(f"'{field_name}' deve ser um número ≥ {lo}")
    return float(value)


def as_choice(value: Any, field_name: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise SettingsError(f"'{field_name}' deve ser um de: {', '.join(choices)}")
    return value
