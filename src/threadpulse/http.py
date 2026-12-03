"""Cliente HTTP único para todas as fontes e para o Discord.

Responsabilidades:

* User-Agent identificável e timeouts em toda requisição;
* intervalo mínimo por host (``set_min_interval``) — educação com APIs gratuitas;
* leitura dos cabeçalhos de rate limit (Reddit, Bluesky e Discord usam variações);
* retry com backoff exponencial + jitter em erros de rede, 429 e 5xx;
* erros tipados (403 bloqueado, 401 auth, 404) que não são repetidos à toa.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

from . import __version__

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = f"ThreadPulse/{__version__} (+https://github.com/rutorin/threadpulse)"


class HttpError(Exception):
    def __init__(self, message: str, status: int | None = None, url: str | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url
        self.body = body


class BlockedError(HttpError):
    """403 — acesso negado (IP bloqueado, endpoint fechado, falta de login...)."""


class AuthError(HttpError):
    """401 — credencial ausente, inválida ou expirada."""


class NotFoundError(HttpError):
    """404 — recurso inexistente (ou endpoint descontinuado)."""


class RateLimitedError(HttpError):
    """429 persistente ou espera maior que ``max_wait_seconds``."""


class NetworkError(HttpError):
    """Falha de conexão/timeout depois de todas as tentativas."""


_WEBHOOK_TOKEN = re.compile(r"(/api/(?:v\d+/)?webhooks/\d+/)[\w\-]+")


def redact(url: str | None) -> str:
    """Esconde o token de webhooks do Discord em logs e mensagens de erro."""
    return _WEBHOOK_TOKEN.sub(r"\1***", url or "")


@dataclass(frozen=True)
class HttpSettings:
    timeout_seconds: float = 20.0
    max_retries: int = 3
    backoff_base_seconds: float = 2.0
    max_wait_seconds: float = 120.0
    user_agent: str = DEFAULT_USER_AGENT


class HttpClient:
    def __init__(
        self,
        settings: HttpSettings | None = None,
        session: requests.Session | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings or HttpSettings()
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = self.settings.user_agent
        self._sleep = sleep
        self._monotonic = monotonic
        self._wall = wall_clock
        self._intervals: dict[str, float] = {}
        self._next_allowed: dict[str, float] = {}

    # -- throttling ---------------------------------------------------------
    def set_min_interval(self, host_or_url: str, seconds: float) -> None:
        host = urlsplit(host_or_url).netloc or host_or_url
        self._intervals[host] = max(seconds, self._intervals.get(host, 0.0))

    def _throttle(self, host: str) -> None:
        wait = self._next_allowed.get(host, 0.0) - self._monotonic()
        if wait > 0:
            if wait > self.settings.max_wait_seconds:
                raise RateLimitedError(f"{host} pediu {wait:.0f}s de espera (limite {self.settings.max_wait_seconds:.0f}s)")
            log.debug("Aguardando %.1fs antes de chamar %s", wait, host)
            self._sleep(wait)
        self._next_allowed[host] = self._monotonic() + self._intervals.get(host, 0.0)

    def _respect_rate_headers(self, host: str, resp: requests.Response) -> None:
        remaining = _first_float(resp.headers, ("x-ratelimit-remaining", "ratelimit-remaining"))
        if remaining is None or remaining > 0:
            return
        reset = _reset_after(resp.headers, self._wall())
        if reset:
            log.debug("Cota de %s esgotada; próxima chamada em %.1fs", host, reset)
            self._next_allowed[host] = max(self._next_allowed.get(host, 0.0), self._monotonic() + reset)

    def _backoff(self, attempt: int) -> float:
        return min(self.settings.backoff_base_seconds * (2**attempt) + random.uniform(0, 1), self.settings.max_wait_seconds)

    # -- requisições --------------------------------------------------------
    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        host = urlsplit(url).netloc
        safe_url = redact(url)
        last_error: HttpError | None = None

        for attempt in range(self.settings.max_retries + 1):
            final = attempt == self.settings.max_retries
            self._throttle(host)
            try:
                resp = self.session.request(
                    method, url, params=params, json=json, headers=headers, timeout=self.settings.timeout_seconds
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = NetworkError(f"falha de rede em {safe_url}: {exc.__class__.__name__}", url=safe_url)
                if final:
                    raise last_error from exc
                wait = self._backoff(attempt)
                log.warning("%s — nova tentativa em %.1fs (%d/%d)", last_error, wait, attempt + 1, self.settings.max_retries)
                self._sleep(wait)
                continue

            self._respect_rate_headers(host, resp)
            status = resp.status_code

            if status == 429 or status >= 500:
                wait = _retry_after(resp, self._wall()) if status == 429 else None
                wait = self._backoff(attempt) if wait is None else wait
                kind = RateLimitedError if status == 429 else HttpError
                last_error = kind(f"HTTP {status} em {safe_url}", status, safe_url, _snippet(resp))
                if final:
                    raise last_error
                if wait > self.settings.max_wait_seconds:
                    raise RateLimitedError(
                        f"HTTP {status} em {safe_url}: espera de {wait:.0f}s excede o limite", status, safe_url
                    )
                log.warning("HTTP %d em %s — nova tentativa em %.1fs (%d/%d)", status, safe_url, wait, attempt + 1, self.settings.max_retries)
                self._sleep(wait)
                continue

            if status >= 400:
                body = _snippet(resp)
                message = f"HTTP {status} em {safe_url}" + (f": {body}" if body else "")
                error_cls = {401: AuthError, 403: BlockedError, 404: NotFoundError}.get(status, HttpError)
                raise error_cls(message, status, safe_url, body)
            return resp

        raise last_error or HttpError(f"falha em {safe_url}")  # pragma: no cover

    def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.request("GET", url, **kwargs)
        try:
            return resp.json()
        except ValueError as exc:
            raise HttpError(f"resposta não é JSON em {redact(url)}", resp.status_code, redact(url)) from exc

    def get_text(self, url: str, **kwargs: Any) -> str:
        return self.request("GET", url, **kwargs).text

    def post_json(self, url: str, payload: Any, **kwargs: Any) -> requests.Response:
        return self.request("POST", url, json=payload, **kwargs)


# -- helpers -----------------------------------------------------------------
def _snippet(resp: requests.Response, limit: int = 200) -> str:
    text = (resp.text or "").strip()
    if text.lstrip().startswith("<"):
        return "(página HTML)"
    return re.sub(r"\s+", " ", text)[:limit]


def _first_float(headers: Any, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = headers.get(key)
        if value not in (None, ""):
            try:
                return float(value)
            except ValueError:
                continue
    return None


def _reset_after(headers: Any, wall_now: float) -> float | None:
    """Segundos até a cota renovar.

    Discord manda ``X-RateLimit-Reset-After`` (segundos); Reddit manda
    ``x-ratelimit-reset`` (segundos); Bluesky e o próprio Discord mandam ``*reset``
    como epoch. Valores > 1e9 são tratados como epoch.
    """
    after = _first_float(headers, ("x-ratelimit-reset-after",))
    if after is not None:
        return after
    reset = _first_float(headers, ("x-ratelimit-reset", "ratelimit-reset"))
    if reset is None:
        return None
    return max(reset - wall_now, 0.0) if reset > 1e9 else reset


def _retry_after(resp: requests.Response, wall_now: float) -> float | None:
    value = resp.headers.get("retry-after")
    if value:
        try:
            return max(float(value), 0.0)
        except ValueError:
            try:
                return max(parsedate_to_datetime(value).timestamp() - wall_now, 0.0)
            except (TypeError, ValueError):
                pass
    try:
        body = resp.json()
        if isinstance(body, dict) and "retry_after" in body:  # Discord
            return max(float(body["retry_after"]), 0.0)
    except ValueError:
        pass
    return _reset_after(resp.headers, wall_now)
