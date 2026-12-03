"""Coletor Reddit (legado — desativado por padrão).

Implementa as duas rotas pedidas no briefing original:

* ``mode: rss``  → ``/r/a+b+c/new/.rss`` e ``/search.rss?q=...&sort=new``
* ``mode: json`` → ``/r/a+b+c/new.json`` e ``/search.json?q=...&sort=new``

**Situação em dezembro de 2026:** o Reddit passou a responder 403 ao JSON sem
login no fim de maio/2026, desligou os feeds RSS em meados de novembro/2026,
parou de aceitar novos pedidos de API em 31/10/2026 e encerra o restante da API
pública em março/2027. Sem uma credencial já aprovada, este coletor não recebe
dados. Ele fica no projeto porque:

1. demonstra o desenho multi-fonte (o motor não sabe de qual rede veio o post);
2. continua útil com ``base_url`` apontando para um espelho/proxy compatível ou
   para dados gravados (testes usam fixtures reais do formato).

Ao receber 403 o coletor para na hora (não insiste) e explica o motivo no log.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from ..http import BlockedError, HttpClient, HttpError, NetworkError, NotFoundError, RateLimitedError
from ..models import Post
from ..textutils import html_to_text, parse_iso
from .base import (
    CollectResult,
    Collector,
    SettingsError,
    as_choice,
    as_float,
    as_int,
    as_str_list,
    unknown_keys,
    utcnow,
)

if TYPE_CHECKING:
    from ..config import InstanceConfig

log = logging.getLogger(__name__)

ATOM = "{http://www.w3.org/2005/Atom}"
_TRAILER = re.compile(r"\s*submitted by\s+/u/\S+.*$", re.IGNORECASE | re.DOTALL)
SHUTDOWN_HINT = (
    "o Reddit fechou o acesso sem login (JSON: 403 desde maio/2026; RSS desligado em nov/2026). "
    "Use o coletor Bluesky ou desative collectors.reddit."
)


class RedditCollector(Collector):
    name = "reddit"
    SETTINGS_DEFAULTS = {
        "enabled": False,
        "mode": "rss",
        "base_url": "https://www.reddit.com",
        "user_agent": None,
        "request_interval_seconds": 7.0,
        "subreddits_per_request": 5,
        "limit": 100,
    }
    SOURCE_DEFAULTS = {"subreddits": [], "searches": []}

    def __init__(
        self, http: HttpClient, settings: dict[str, Any], clock: Callable[[], datetime] = utcnow
    ) -> None:
        super().__init__(http, settings, clock)
        self.base = self.settings["base_url"].rstrip("/")
        http.set_min_interval(self.base, self.settings["request_interval_seconds"])
        self._headers = {"User-Agent": self.settings["user_agent"]} if self.settings["user_agent"] else None
        self._cache: dict[str, list[Post]] = {}
        self._blocked: str | None = None

    @classmethod
    def validate_settings(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if bad := unknown_keys(raw, cls.SETTINGS_DEFAULTS):
            raise SettingsError(f"chaves desconhecidas: {', '.join(bad)}")
        cfg = {**cls.SETTINGS_DEFAULTS, **raw}
        cfg["mode"] = as_choice(cfg["mode"], "mode", ("rss", "json"))
        cfg["subreddits_per_request"] = as_int(cfg["subreddits_per_request"], "subreddits_per_request", 1, 25)
        cfg["limit"] = as_int(cfg["limit"], "limit", 1, 100)
        cfg["request_interval_seconds"] = as_float(cfg["request_interval_seconds"], "request_interval_seconds", 2.0)
        return cfg

    @classmethod
    def validate_source(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if bad := unknown_keys(raw, cls.SOURCE_DEFAULTS):
            raise SettingsError(f"chaves desconhecidas: {', '.join(bad)}")
        cfg = {**cls.SOURCE_DEFAULTS, **raw}
        cfg["subreddits"] = [s.removeprefix("r/").strip("/") for s in as_str_list(cfg["subreddits"], "subreddits")]
        searches = []
        for item in cfg["searches"] or []:
            if isinstance(item, str) and item.strip():
                searches.append({"query": item.strip(), "subreddit": None})
            elif isinstance(item, dict) and isinstance(item.get("query"), str) and item["query"].strip():
                sub = item.get("subreddit")
                searches.append({"query": item["query"].strip(), "subreddit": sub.removeprefix("r/") if sub else None})
            else:
                raise SettingsError("'searches' aceita textos ou {query, subreddit}")
        cfg["searches"] = searches
        if not cfg["subreddits"] and not searches:
            raise SettingsError("informe 'subreddits' e/ou 'searches'")
        return cfg

    # -- montagem das URLs -------------------------------------------------
    def build_requests(self, src: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
        mode = self.settings["mode"]
        limit = self.settings["limit"]
        ext = ".rss" if mode == "rss" else ".json"
        extra = {} if mode == "rss" else {"raw_json": 1}
        reqs = []
        subs = src["subreddits"]
        size = self.settings["subreddits_per_request"]
        for i in range(0, len(subs), size):
            chunk = "+".join(subs[i : i + size])
            path = f"/r/{chunk}/new/.rss" if mode == "rss" else f"/r/{chunk}/new.json"
            reqs.append((f"r/{chunk}", self.base + path, {"limit": limit, **extra}))
        for search in src["searches"]:
            params = {"q": search["query"], "sort": "new", "t": "day", "limit": limit, **extra}
            if search["subreddit"]:
                url = f"{self.base}/r/{search['subreddit']}/search{ext}"
                params["restrict_sr"] = 1
                label = f'r/{search["subreddit"]} · busca "{search["query"]}"'
            else:
                url = f"{self.base}/search{ext}"
                label = f'Reddit · busca "{search["query"]}"'
            reqs.append((label, url, params))
        return reqs

    # -- coleta ------------------------------------------------------------
    def collect(self, instance: "InstanceConfig") -> CollectResult:
        result = CollectResult()
        if self._blocked:
            return result
        requests_ = self.build_requests(instance.sources["reddit"])
        not_found = 0
        for label, url, params in requests_:
            key = f"{url}?{sorted(params.items())}"
            if key in self._cache:  # mesma listagem usada por duas instâncias
                result.posts.extend(self._cache[key])
                continue
            try:
                if self.settings["mode"] == "rss":
                    posts = self.parse_rss(self.http.get_text(url, params=params, headers=self._headers), label)
                else:
                    posts = self.parse_json(self.http.get_json(url, params=params, headers=self._headers), label)
            except BlockedError as exc:
                self._blocked = str(exc)
                result.errors.append(f"reddit: 403 — {SHUTDOWN_HINT}")
                log.error("Reddit bloqueado (%s). %s", exc, SHUTDOWN_HINT)
                break
            except (NetworkError, RateLimitedError) as exc:
                self._blocked = str(exc)
                result.errors.append(f"reddit: {exc}")
                log.error("Reddit indisponível nesta execução: %s", exc)
                break
            except NotFoundError as exc:
                not_found += 1
                result.errors.append(f"reddit {label}: {exc}")
                log.warning("Reddit %s: não encontrado (subreddit privado/banido ou feed descontinuado)", label)
                continue
            except (HttpError, ET.ParseError) as exc:
                result.errors.append(f"reddit {label}: {exc}")
                log.warning("Reddit %s: %s", label, exc)
                continue
            self._cache[key] = posts
            result.posts.extend(posts)
        if requests_ and not_found == len(requests_):
            log.error("Reddit: todas as listagens deram 404 — %s", SHUTDOWN_HINT)
        log.info("Reddit [%s]: %d posts em %d listagens", instance.id, len(result.posts), len(requests_))
        return result

    # -- parsing -----------------------------------------------------------
    def parse_json(self, data: Any, label: str) -> list[Post]:
        posts = []
        children = (data or {}).get("data", {}).get("children", []) if isinstance(data, dict) else []
        for child in children:
            if child.get("kind") != "t3":
                continue
            d = child.get("data") or {}
            if d.get("stickied") or not d.get("name"):
                continue
            permalink = d.get("permalink") or ""
            posts.append(
                Post(
                    id=f"reddit:{d['name']}",
                    source="reddit",
                    origin=f"r/{d.get('subreddit', '?')}",
                    title=d.get("title") or "",
                    body=d.get("selftext") or "",
                    url=f"https://www.reddit.com{permalink}" if permalink.startswith("/") else (d.get("url") or ""),
                    created_at=datetime.fromtimestamp(float(d.get("created_utc") or 0), tz=timezone.utc),
                    author=d.get("author"),
                    author_url=f"https://www.reddit.com/user/{d['author']}" if d.get("author") else None,
                    metrics={"score": int(d.get("score") or 0), "comments": int(d.get("num_comments") or 0)},
                    flair=d.get("link_flair_text"),
                    nsfw=bool(d.get("over_18")),
                )
            )
        return posts

    def parse_rss(self, xml_text: str, label: str) -> list[Post]:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
        posts = []
        for entry in root.findall(f"{ATOM}entry"):
            post_id = (entry.findtext(f"{ATOM}id") or "").strip()
            if not post_id.startswith("t3_"):
                continue
            link = entry.find(f"{ATOM}link")
            category = entry.find(f"{ATOM}category")
            author = (entry.findtext(f"{ATOM}author/{ATOM}name") or "").strip().removeprefix("/u/")
            created = parse_iso(entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated"))
            body = _TRAILER.sub("", html_to_text(entry.findtext(f"{ATOM}content") or "")).strip()
            subreddit = category.get("term") if category is not None else None
            posts.append(
                Post(
                    id=f"reddit:{post_id}",
                    source="reddit",
                    origin=f"r/{subreddit}" if subreddit else label,
                    title=(entry.findtext(f"{ATOM}title") or "").strip(),
                    body=body,
                    url=link.get("href", "") if link is not None else "",
                    created_at=created or self.clock(),
                    author=author or None,
                    author_url=f"https://www.reddit.com/user/{author}" if author else None,
                )
            )
        return posts
