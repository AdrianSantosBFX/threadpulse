"""Carregamento e validação de ``config.yaml``.

Nada de regra fica no código: subreddits/buscas, dicionários, pesos, limites e
canais vivem na config. Segredos (URLs de webhook, senha de app) ficam no ``.env``
ou nos *secrets* do GitHub, referenciados por nome de variável.

Erros trazem o caminho exato do campo (ex.: ``instances[1].rules.must_match[0].terms[3]``).
Chaves desconhecidas geram aviso, para pegar erros de digitação.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .collectors import REGISTRY, SettingsError
from .http import DEFAULT_USER_AGENT, HttpSettings
from .matching import KeywordGroup, Rules, Term, TermSyntaxError
from .textutils import normalize


class ConfigError(Exception):
    """Configuração inválida."""


SUPPORTED_GUARD_LANGUAGES = {"pt", "en"}

DEFAULT_RULES: dict[str, Any] = {
    "max_age_hours": 12,
    "min_score": 5,
    "title_weight": 1.5,
    "min_intent_hits": 1,
    "max_hits_per_group": 3,
    "signal_cap": 3,
    "max_gap_words": 3,
    "skip_nsfw": True,
    "skip_replies": True,
    "language_guard": True,
    "must_match": [],
    "intent_keywords": {},
    "signal_keywords": {},
    "penalty_keywords": {},
    "negative_keywords": [],
    "blocked_authors": [],
    "negative_flairs": [],
}
# Listas em defaults.rules que são SOMADAS às da instância (as demais chaves são sobrescritas).
ADDITIVE_RULE_KEYS = ("negative_keywords", "blocked_authors", "negative_flairs")

_TOP_KEYS = {"version", "http", "discord", "storage", "collectors", "defaults", "instances"}
_HTTP_KEYS = {"timeout_seconds", "max_retries", "max_wait_seconds", "user_agent"}
_DISCORD_KEYS = {"username", "avatar_url", "max_alerts_per_run", "snippet_chars", "min_interval_seconds"}
_STORAGE_KEYS = {"path", "retention_days"}
_INSTANCE_KEYS = {"id", "label", "language", "enabled", "webhook_env", "color", "sources", "rules"}
_GROUP_KEYS = {"name", "weight", "terms"}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


@dataclass(frozen=True)
class DiscordConfig:
    username: str = "ThreadPulse"
    avatar_url: str | None = None
    max_alerts_per_run: int = 15
    snippet_chars: int = 350
    min_interval_seconds: float = 1.0


@dataclass(frozen=True)
class StorageConfig:
    path: Path = Path("data/threadpulse.db")
    retention_days: int = 14


@dataclass(frozen=True)
class InstanceConfig:
    id: str
    label: str
    language: str
    enabled: bool
    webhook_env: str
    color: int
    rules: Rules
    sources: dict[str, dict[str, Any]]

    @property
    def locale(self) -> str:
        return "pt" if self.language == "pt" else "en"

    @property
    def webhook_url(self) -> str | None:
        value = os.getenv(self.webhook_env, "").strip()
        return value or None


@dataclass(frozen=True)
class AppConfig:
    http: HttpSettings
    discord: DiscordConfig
    storage: StorageConfig
    collectors: dict[str, dict[str, Any]]
    instances: tuple[InstanceConfig, ...]
    warnings: tuple[str, ...] = ()
    path: Path | None = None
    version: int = 1

    def instance(self, instance_id: str) -> InstanceConfig:
        for inst in self.instances:
            if inst.id == instance_id:
                return inst
        known = ", ".join(i.id for i in self.instances)
        raise ConfigError(f"instância '{instance_id}' não existe (disponíveis: {known})")


# -- API pública ---------------------------------------------------------------
def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"arquivo de configuração não encontrado: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML inválido em {path}: {exc}") from exc
    return parse_config(raw, base_dir=path.resolve().parent, path=path)


def parse_config(raw: Any, base_dir: Path | None = None, path: Path | None = None) -> AppConfig:
    v = _Validator()
    root = v.mapping(raw, "config")
    v.check_keys(root, _TOP_KEYS, "config")
    base_dir = base_dir or Path.cwd()

    version = root.get("version", 1)
    if version != 1:
        raise ConfigError(f"version: {version!r} não suportada (use 1)")

    # http
    http_raw = v.mapping(root.get("http") or {}, "http")
    v.check_keys(http_raw, _HTTP_KEYS, "http")
    http = HttpSettings(
        timeout_seconds=v.number(http_raw.get("timeout_seconds", 20), "http.timeout_seconds", 1),
        max_retries=v.integer(http_raw.get("max_retries", 3), "http.max_retries", 0, 10),
        max_wait_seconds=v.number(http_raw.get("max_wait_seconds", 120), "http.max_wait_seconds", 1),
        user_agent=os.getenv("THREADPULSE_USER_AGENT") or v.text(http_raw.get("user_agent", DEFAULT_USER_AGENT), "http.user_agent"),
    )

    # discord
    d_raw = v.mapping(root.get("discord") or {}, "discord")
    v.check_keys(d_raw, _DISCORD_KEYS, "discord")
    discord = DiscordConfig(
        username=v.text(d_raw.get("username", "ThreadPulse"), "discord.username")[:80],
        avatar_url=d_raw.get("avatar_url") or None,
        max_alerts_per_run=v.integer(d_raw.get("max_alerts_per_run", 15), "discord.max_alerts_per_run", 1, 200),
        snippet_chars=v.integer(d_raw.get("snippet_chars", 350), "discord.snippet_chars", 50, 3500),
        min_interval_seconds=v.number(d_raw.get("min_interval_seconds", 1.0), "discord.min_interval_seconds", 0),
    )

    # storage
    s_raw = v.mapping(root.get("storage") or {}, "storage")
    v.check_keys(s_raw, _STORAGE_KEYS, "storage")
    db_path = Path(os.getenv("THREADPULSE_DB") or v.text(s_raw.get("path", "data/threadpulse.db"), "storage.path"))
    storage = StorageConfig(
        path=db_path if db_path.is_absolute() else base_dir / db_path,
        retention_days=v.integer(s_raw.get("retention_days", 14), "storage.retention_days", 0, 3650),
    )

    # collectors
    c_raw = v.mapping(root.get("collectors") or {}, "collectors")
    collectors: dict[str, dict[str, Any]] = {}
    for name in REGISTRY:
        settings = v.mapping(c_raw.get(name) or {}, f"collectors.{name}")
        try:
            collectors[name] = REGISTRY[name].validate_settings(settings)
        except SettingsError as exc:
            raise ConfigError(f"collectors.{name}: {exc}") from exc
    for name in c_raw:
        if name not in REGISTRY:
            raise ConfigError(f"collectors.{name}: coletor desconhecido (disponíveis: {', '.join(REGISTRY)})")

    # defaults + instances
    defaults = v.mapping(root.get("defaults") or {}, "defaults")
    v.check_keys(defaults, {"rules"}, "defaults")
    default_rules = v.mapping(defaults.get("rules") or {}, "defaults.rules")
    v.check_keys(default_rules, set(DEFAULT_RULES), "defaults.rules")

    raw_instances = v.sequence(root.get("instances"), "instances")
    if not raw_instances:
        raise ConfigError("instances: defina pelo menos uma instância")
    instances = []
    seen_ids: set[str] = set()
    for i, raw_inst in enumerate(raw_instances):
        inst = _parse_instance(v, raw_inst, f"instances[{i}]", default_rules, collectors)
        if inst.id in seen_ids:
            raise ConfigError(f"instances[{i}].id: '{inst.id}' repetido")
        seen_ids.add(inst.id)
        instances.append(inst)

    return AppConfig(
        http=http,
        discord=discord,
        storage=storage,
        collectors=collectors,
        instances=tuple(instances),
        warnings=tuple(v.warnings),
        path=path,
        version=1,
    )


# -- partes ------------------------------------------------------------------
def _parse_instance(
    v: "_Validator", raw: Any, where: str, default_rules: dict[str, Any], collectors: dict[str, dict[str, Any]]
) -> InstanceConfig:
    data = v.mapping(raw, where)
    v.check_keys(data, _INSTANCE_KEYS, where)

    inst_id = v.text(data.get("id"), f"{where}.id")
    if not _ID_RE.match(inst_id):
        raise ConfigError(f"{where}.id: use minúsculas, números, '-' ou '_' (ex.: pt-br)")
    language = v.text(data.get("language"), f"{where}.language").lower().split("-")[0].split("_")[0]
    label = v.text(data.get("label", inst_id.upper()), f"{where}.label")
    webhook_env = v.text(data.get("webhook_env"), f"{where}.webhook_env")
    if not re.match(r"^[A-Z_][A-Z0-9_]*$", webhook_env):
        raise ConfigError(f"{where}.webhook_env: deve ser o NOME de uma variável (ex.: DISCORD_WEBHOOK_PTBR), não a URL")

    rules_raw = v.mapping(data.get("rules") or {}, f"{where}.rules")
    v.check_keys(rules_raw, set(DEFAULT_RULES), f"{where}.rules")
    rules = _parse_rules(v, default_rules, rules_raw, f"{where}.rules")
    if rules.language_guard and language not in SUPPORTED_GUARD_LANGUAGES:
        v.warn(f"{where}: language_guard só conhece pt/en; desativado para '{language}'")
        rules = _replace(rules, language_guard=False)

    sources_raw = v.mapping(data.get("sources"), f"{where}.sources")
    if not sources_raw:
        raise ConfigError(f"{where}.sources: defina pelo menos uma fonte ({', '.join(REGISTRY)})")
    sources: dict[str, dict[str, Any]] = {}
    for name, src in sources_raw.items():
        if name not in REGISTRY:
            raise ConfigError(f"{where}.sources.{name}: fonte desconhecida (disponíveis: {', '.join(REGISTRY)})")
        try:
            sources[name] = REGISTRY[name].validate_source(v.mapping(src or {}, f"{where}.sources.{name}"))
        except SettingsError as exc:
            raise ConfigError(f"{where}.sources.{name}: {exc}") from exc
        if not collectors[name].get("enabled"):
            v.warn(f"{where}.sources.{name}: ignorada porque collectors.{name}.enabled = false")

    return InstanceConfig(
        id=inst_id,
        label=label,
        language=language,
        enabled=v.boolean(data.get("enabled", True), f"{where}.enabled"),
        webhook_env=webhook_env,
        color=_parse_color(data.get("color", "#5865F2"), f"{where}.color"),
        rules=rules,
        sources=sources,
    )


def _parse_rules(v: "_Validator", defaults: dict[str, Any], own: dict[str, Any], where: str) -> Rules:
    merged = {**DEFAULT_RULES}
    merged.update({k: val for k, val in defaults.items() if k not in ADDITIVE_RULE_KEYS})
    merged.update({k: val for k, val in own.items() if k not in ADDITIVE_RULE_KEYS})
    for key in ADDITIVE_RULE_KEYS:
        merged[key] = _as_list(defaults.get(key)) + _as_list(own.get(key))

    max_gap = v.integer(merged["max_gap_words"], f"{where}.max_gap_words", 0, 20)

    groups = []
    for gi, graw in enumerate(v.sequence(merged["must_match"], f"{where}.must_match")):
        gwhere = f"{where}.must_match[{gi}]"
        g = v.mapping(graw, gwhere)
        v.check_keys(g, _GROUP_KEYS, gwhere)
        terms = _parse_terms(v, g.get("terms"), f"{gwhere}.terms", max_gap)
        if not terms:
            raise ConfigError(f"{gwhere}.terms: o grupo precisa de pelo menos um termo")
        groups.append(
            KeywordGroup(
                name=v.text(g.get("name", f"grupo{gi + 1}"), f"{gwhere}.name"),
                terms=tuple(terms),
                weight=v.number(g.get("weight", 1), f"{gwhere}.weight", 0),
            )
        )

    intent = _parse_terms(v, merged["intent_keywords"], f"{where}.intent_keywords", max_gap)
    min_intent_hits = v.integer(merged["min_intent_hits"], f"{where}.min_intent_hits", 0, 50)
    if not intent and min_intent_hits:
        v.warn(f"{where}: intent_keywords vazio — min_intent_hits ajustado para 0")
        min_intent_hits = 0

    return Rules(
        max_age_hours=v.number(merged["max_age_hours"], f"{where}.max_age_hours", 0.1),
        min_score=v.number(merged["min_score"], f"{where}.min_score", 0),
        title_weight=v.number(merged["title_weight"], f"{where}.title_weight", 1),
        min_intent_hits=min_intent_hits,
        max_hits_per_group=v.integer(merged["max_hits_per_group"], f"{where}.max_hits_per_group", 1, 50),
        signal_cap=v.number(merged["signal_cap"], f"{where}.signal_cap", 0),
        skip_nsfw=v.boolean(merged["skip_nsfw"], f"{where}.skip_nsfw"),
        skip_replies=v.boolean(merged["skip_replies"], f"{where}.skip_replies"),
        language_guard=v.boolean(merged["language_guard"], f"{where}.language_guard"),
        must_match=tuple(groups),
        intent=tuple(intent),
        signals=tuple(_parse_terms(v, merged["signal_keywords"], f"{where}.signal_keywords", max_gap)),
        penalties=tuple(_parse_terms(v, merged["penalty_keywords"], f"{where}.penalty_keywords", max_gap)),
        negatives=tuple(_parse_terms(v, merged["negative_keywords"], f"{where}.negative_keywords", max_gap)),
        blocked_authors=frozenset(a.casefold() for a in _str_items(v, merged["blocked_authors"], f"{where}.blocked_authors")),
        negative_flairs=frozenset(normalize(f) for f in _str_items(v, merged["negative_flairs"], f"{where}.negative_flairs")),
    )


def _parse_terms(v: "_Validator", value: Any, where: str, max_gap: int) -> list[Term]:
    """Aceita ``{termo: peso}``, ``[termo, ...]`` ou ``[{term: x, weight: y}, ...]``."""
    if value in (None, [], {}):
        return []
    items: list[tuple[str, Any, str]] = []
    if isinstance(value, dict):
        items = [(str(k), w, f"{where}[{k!r}]") for k, w in value.items()]
    elif isinstance(value, list):
        for i, item in enumerate(value):
            if isinstance(item, str):
                items.append((item, 1, f"{where}[{i}]"))
            elif isinstance(item, dict) and "term" in item:
                items.append((str(item["term"]), item.get("weight", 1), f"{where}[{i}]"))
            else:
                raise ConfigError(f"{where}[{i}]: use um texto ou {{term: ..., weight: ...}}")
    else:
        raise ConfigError(f"{where}: use uma lista de termos ou um mapa termo: peso")

    terms: list[Term] = []
    seen: set[str] = set()
    for raw, weight, item_where in items:
        key = normalize(raw)
        if key in seen:
            v.warn(f"{item_where}: termo repetido '{raw}'")
            continue
        seen.add(key)
        weight = 1 if weight is None else weight
        try:
            terms.append(Term.parse(raw, v.number(weight, item_where, 0), max_gap))
        except TermSyntaxError as exc:
            raise ConfigError(f"{item_where}: {exc}") from exc
    return terms


def _parse_color(value: Any, where: str) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFF:
        return value
    if isinstance(value, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", value.strip()):
        return int(value.strip().lstrip("#"), 16)
    raise ConfigError(f"{where}: use uma cor hexadecimal como \"#5865F2\"")


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, dict):
        return list(value.keys())
    return list(value) if isinstance(value, list) else [value]


def _str_items(v: "_Validator", value: Any, where: str) -> list[str]:
    items = v.sequence(value, where)
    for i, item in enumerate(items):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"{where}[{i}]: deve ser um texto")
    return [s.strip() for s in items]


def _replace(rules: Rules, **changes: Any) -> Rules:
    from dataclasses import replace

    return replace(rules, **changes)


@dataclass
class _Validator:
    warnings: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def check_keys(self, data: dict[str, Any], allowed: set[str], where: str) -> None:
        for key in sorted(set(data) - allowed):
            self.warn(f"{where}.{key}: chave desconhecida (erro de digitação?) — ignorada")

    def mapping(self, value: Any, where: str) -> dict[str, Any]:
        if value is None:
            raise ConfigError(f"{where}: campo obrigatório")
        if not isinstance(value, dict):
            raise ConfigError(f"{where}: esperado um mapa (chave: valor)")
        return value

    def sequence(self, value: Any, where: str) -> list[Any]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ConfigError(f"{where}: esperado uma lista")
        return value

    def text(self, value: Any, where: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{where}: esperado um texto não vazio")
        return value.strip()

    def number(self, value: Any, where: str, minimum: float | None = None) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{where}: esperado um número")
        if minimum is not None and value < minimum:
            raise ConfigError(f"{where}: deve ser ≥ {minimum:g}")
        return float(value)

    def integer(self, value: Any, where: str, lo: int, hi: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise ConfigError(f"{where}: esperado um inteiro entre {lo} e {hi}")
        return value

    def boolean(self, value: Any, where: str) -> bool:
        if not isinstance(value, bool):
            raise ConfigError(f"{where}: esperado true ou false")
        return value
