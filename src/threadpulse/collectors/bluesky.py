"""Coletor Bluesky (AT Protocol) — fonte ao vivo padrão do ThreadPulse.

Usa ``app.bsky.feed.searchPosts`` com ``sort=latest``, ``since`` (janela de idade da
instância) e ``lang`` (filtro nativo de idioma do post).

Autenticação (``collectors.bluesky.auth``):

* ``auto`` (padrão) — usa senha de app se ``BLUESKY_HANDLE`` e
  ``BLUESKY_APP_PASSWORD`` existirem; senão tenta a busca anônima.
* ``app_password`` — exige as credenciais.
* ``anonymous`` — nunca faz login.

A busca anônima pode responder 403 (principalmente a partir de IPs de nuvem, como os
runners do GitHub Actions). Com senha de app, a busca vai para o PDS
(``bsky.social``), que repassa ao AppView. Senha de app é gratuita e revogável:
bsky.app → Configurações → Privacidade e segurança → Senhas de app. Nunca use a
senha principal da conta.

Cada execução faz no máximo um login. O Bluesky limita ``createSession`` por conta,
então rodar a cada 15–30 min fica bem abaixo do teto.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Callable

from ..http import AuthError, BlockedError, HttpClient, HttpError, NetworkError, RateLimitedError
from ..models import Post
from ..textutils import parse_iso, to_iso_z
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
    from datetime import datetime

    from ..config import InstanceConfig

log = logging.getLogger(__name__)

NSFW_LABELS = frozenset({"porn", "sexual", "nudity", "graphic-media", "gore"})


class BlueskyCollector(Collector):
    name = "bluesky"
    SETTINGS_DEFAULTS = {
        "enabled": True,
        "auth": "auto",
        "appview_url": "https://api.bsky.app",
        "pds_url": "https://bsky.social",
        "limit": 50,
        "sort": "latest",
        "request_interval_seconds": 1.0,
    }
    # lang: None = usa o idioma da instância; "any" = sem filtro de idioma.
    SOURCE_DEFAULTS = {"queries": [], "lang": None, "limit": None}

    def __init__(
        self,
        http: HttpClient,
        settings: dict[str, Any],
        clock: Callable[[], "datetime"] = utcnow,
        *,
        handle: str | None = None,
        app_password: str | None = None,
    ) -> None:
        super().__init__(http, settings, clock)
        self.handle = handle if handle is not None else os.getenv("BLUESKY_HANDLE", "").strip()
        self.app_password = (
            app_password if app_password is not None else os.getenv("BLUESKY_APP_PASSWORD", "").strip()
        )
        self.appview = self.settings["appview_url"].rstrip("/")
        self.pds = self.settings["pds_url"].rstrip("/")
        for base in (self.appview, self.pds):
            http.set_min_interval(base, self.settings["request_interval_seconds"])
        self._access_jwt: str | None = None
        self._refresh_jwt: str | None = None
        self._disabled_reason: str | None = None

    # -- validação ----------------------------------------------------------
    @classmethod
    def validate_settings(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if bad := unknown_keys(raw, cls.SETTINGS_DEFAULTS):
            raise SettingsError(f"chaves desconhecidas: {', '.join(bad)}")
        cfg = {**cls.SETTINGS_DEFAULTS, **raw}
        cfg["auth"] = as_choice(cfg["auth"], "auth", ("auto", "app_password", "anonymous"))
        cfg["sort"] = as_choice(cfg["sort"], "sort", ("latest", "top"))
        cfg["limit"] = as_int(cfg["limit"], "limit", 1, 100)
        cfg["request_interval_seconds"] = as_float(cfg["request_interval_seconds"], "request_interval_seconds")
        return cfg

    @classmethod
    def validate_source(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if bad := unknown_keys(raw, cls.SOURCE_DEFAULTS):
            raise SettingsError(f"chaves desconhecidas: {', '.join(bad)}")
        cfg = {**cls.SOURCE_DEFAULTS, **raw}
        cfg["queries"] = as_str_list(cfg["queries"], "queries")
        if not cfg["queries"]:
            raise SettingsError("'queries' precisa de pelo menos uma busca")
        if cfg["lang"] is not None and not isinstance(cfg["lang"], str):
            raise SettingsError("'lang' deve ser um código de idioma (ex.: pt, en) ou 'any'")
        if cfg["limit"] is not None:
            cfg["limit"] = as_int(cfg["limit"], "limit", 1, 100)
        return cfg

    # -- autenticação -------------------------------------------------------
    @property
    def uses_auth(self) -> bool:
        mode = self.settings["auth"]
        has_creds = bool(self.handle and self.app_password)
        return mode == "app_password" or (mode == "auto" and has_creds)

    def _login(self) -> None:
        if not (self.handle and self.app_password):
            raise AuthError("auth=app_password, mas BLUESKY_HANDLE/BLUESKY_APP_PASSWORD não estão definidos")
        data = self.http.post_json(
            f"{self.pds}/xrpc/com.atproto.server.createSession",
            {"identifier": self.handle, "password": self.app_password},
        ).json()
        self._access_jwt = data["accessJwt"]
        self._refresh_jwt = data.get("refreshJwt")
        log.info("Bluesky: sessão iniciada como %s", data.get("handle", self.handle))

    def _refresh(self) -> None:
        if self._refresh_jwt:
            try:
                data = self.http.request(
                    "POST",
                    f"{self.pds}/xrpc/com.atproto.server.refreshSession",
                    headers={"Authorization": f"Bearer {self._refresh_jwt}"},
                ).json()
                self._access_jwt, self._refresh_jwt = data["accessJwt"], data.get("refreshJwt")
                return
            except HttpError:
                log.info("Bluesky: refresh falhou, refazendo login")
        self._login()

    # -- coleta -------------------------------------------------------------
    def collect(self, instance: "InstanceConfig") -> CollectResult:
        result = CollectResult()
        if self._disabled_reason:
            return result
        src = instance.sources["bluesky"]
        lang = src.get("lang") or instance.language
        lang = None if str(lang).lower() in ("any", "all", "*") else lang
        limit = src.get("limit") or self.settings["limit"]
        since = self.clock() - timedelta(hours=instance.rules.max_age_hours)

        for query in src["queries"]:
            try:
                data = self._search(query, lang, since, limit)
            except (BlockedError, AuthError, NetworkError, RateLimitedError) as exc:
                # Falha que afeta todas as buscas: para já, sem martelar a API.
                self._disabled_reason = str(exc)
                result.errors.append(f"bluesky: {exc}")
                log.error("Bluesky desativado nesta execução: %s", exc)
                break
            except HttpError as exc:
                result.errors.append(f'bluesky busca "{query}": {exc}')
                log.warning('Bluesky: falha na busca "%s": %s', query, exc)
                continue
            raw_posts = data.get("posts") if isinstance(data, dict) else None
            for view in raw_posts or []:
                post = self.parse_post(view, query)
                if post:
                    result.posts.append(post)
        log.info("Bluesky [%s]: %d posts em %d buscas", instance.id, len(result.posts), len(src["queries"]))
        return result

    def _search(self, query: str, lang: str | None, since: "datetime", limit: int) -> Any:
        params: dict[str, Any] = {
            "q": query,
            "sort": self.settings["sort"],
            "limit": limit,
            "since": to_iso_z(since),
        }
        if lang:
            params["lang"] = lang

        if not self.uses_auth:
            try:
                return self.http.get_json(f"{self.appview}/xrpc/app.bsky.feed.searchPosts", params=params)
            except BlockedError as exc:
                raise BlockedError(
                    "a busca anônima respondeu 403. Crie uma senha de app no Bluesky e defina "
                    "BLUESKY_HANDLE e BLUESKY_APP_PASSWORD (.env ou secrets do GitHub).",
                    exc.status,
                    exc.url,
                ) from exc

        if not self._access_jwt:
            self._login()
        url = f"{self.pds}/xrpc/app.bsky.feed.searchPosts"
        try:
            return self.http.get_json(url, params=params, headers=self._auth_headers())
        except (AuthError, HttpError) as exc:
            expired = isinstance(exc, AuthError) or "ExpiredToken" in exc.body or "InvalidToken" in exc.body
            if not expired:
                raise
            self._refresh()
            return self.http.get_json(url, params=params, headers=self._auth_headers())

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._access_jwt}"}

    # -- parsing ------------------------------------------------------------
    def parse_post(self, view: dict[str, Any], query: str) -> Post | None:
        """Converte um ``PostView`` da API em :class:`Post`."""
        if not isinstance(view, dict):
            return None
        uri = view.get("uri")
        author = view.get("author") or {}
        record = view.get("record") or {}
        handle = author.get("handle") or author.get("did")
        if not uri or not handle:
            return None
        rkey = uri.rstrip("/").rsplit("/", 1)[-1]

        created = parse_iso(record.get("createdAt"))
        indexed = parse_iso(view.get("indexedAt"))
        # createdAt vem do cliente e pode estar no futuro/errado; indexedAt é do servidor.
        if created is None or (indexed and created > indexed + timedelta(minutes=5)):
            created = indexed or self.clock()

        labels = {
            label.get("val")
            for label in (view.get("labels") or []) + (author.get("labels") or [])
            if isinstance(label, dict)
        }
        return Post(
            id=f"bluesky:{uri}",
            source="bluesky",
            origin=f'Bluesky · busca "{query}"',
            title="",
            body=record.get("text") or "",
            url=f"https://bsky.app/profile/{handle}/post/{rkey}",
            created_at=created,
            author=handle,
            author_url=f"https://bsky.app/profile/{handle}",
            metrics={
                "likes": int(view.get("likeCount") or 0),
                "replies": int(view.get("replyCount") or 0),
                "reposts": int(view.get("repostCount") or 0),
            },
            nsfw=bool(labels & NSFW_LABELS),
            is_reply="reply" in record,
            langs=tuple(record.get("langs") or ()),
        )
