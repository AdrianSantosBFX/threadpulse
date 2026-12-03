"""Notificador Discord via Webhook (Embeds).

* ``allowed_mentions: {parse: []}`` — um post contendo ``@everyone`` nunca pinga o servidor.
* Markdown do post é escapado (inclusive links mascarados ``[texto](url)``).
* Limites do Discord respeitados (título 256, campo 1024, total 6000 caracteres).
* Rate limit: cabeçalhos ``X-RateLimit-*`` + ``retry_after`` do 429, via :class:`HttpClient`.
* A URL do webhook é segredo: nunca aparece inteira em logs.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from ..config import DiscordConfig, InstanceConfig
from ..http import AuthError, HttpClient, HttpError, NotFoundError, redact
from ..i18n import TIER_EMOJI, labels
from ..textutils import humanize_age, quote_block, truncate
from .base import Alert, Notifier, NotifierDisabled

log = logging.getLogger(__name__)

WEBHOOK_RE = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w\-]+$")

EMBED_TITLE_MAX = 256
EMBED_FIELD_MAX = 1024
EMBED_TOTAL_MAX = 6000


def is_valid_webhook(url: str | None) -> bool:
    return bool(url and WEBHOOK_RE.match(url.strip()))


def build_embed(alert: Alert, discord: DiscordConfig, now: datetime | None = None) -> dict[str, Any]:
    inst, post, result = alert.instance, alert.post, alert.result
    L = labels(inst.locale)
    now = now or datetime.now(timezone.utc)

    title = truncate(f"[{inst.label}] {post.display_title}", EMBED_TITLE_MAX)
    snippet = truncate(post.body.strip(), discord.snippet_chars) if post.body.strip() else ""
    # Sem título próprio (Bluesky), o texto já está no título; evita repetir se for curto.
    if not post.title.strip() and len(post.body.strip()) <= 120:
        snippet = ""

    fields = [
        {"name": L["origin"], "value": truncate(post.origin, EMBED_FIELD_MAX), "inline": True},
        {"name": L["posted"], "value": humanize_age(now - post.created_at, inst.locale), "inline": True},
        {
            "name": L["relevance"],
            "value": f"{TIER_EMOJI[result.tier]} {result.score:g} ({L[result.tier]})",
            "inline": True,
        },
    ]
    reasons = result.reason_lines(L)
    if reasons:
        fields.append(
            {"name": L["why"], "value": truncate("\n".join(f"• {r}" for r in reasons), EMBED_FIELD_MAX), "inline": False}
        )
    if post.metrics:
        metrics = " · ".join(f"{value} {L.get(key, key)}" for key, value in post.metrics.items())
        fields.append({"name": L["engagement"], "value": truncate(metrics, EMBED_FIELD_MAX), "inline": True})
    fields.append({"name": L["action"], "value": f"[{L['open']}]({post.url})", "inline": False})

    embed: dict[str, Any] = {
        "title": title,
        "url": post.url,
        "color": inst.color,
        "fields": fields,
        "footer": {"text": L["footer"].format(instance=inst.id)},
        "timestamp": post.created_at.astimezone(timezone.utc).isoformat(),
    }
    if snippet:
        embed["description"] = quote_block(snippet)
    if post.author:
        author: dict[str, Any] = {"name": truncate(post.author, EMBED_TITLE_MAX)}
        if post.author_url:
            author["url"] = post.author_url
        embed["author"] = author
    return _fit_total(embed)


def _fit_total(embed: dict[str, Any]) -> dict[str, Any]:
    """Garante o teto de 6000 caracteres somados do embed, encurtando a descrição."""

    def total(e: dict[str, Any]) -> int:
        size = len(e.get("title", "")) + len(e.get("description", "")) + len(e.get("footer", {}).get("text", ""))
        size += len(e.get("author", {}).get("name", ""))
        size += sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))
        return size

    excess = total(embed) - EMBED_TOTAL_MAX
    if excess > 0 and "description" in embed:
        embed["description"] = truncate(embed["description"], max(len(embed["description"]) - excess, 0))
    return embed


def build_payload(alert: Alert, discord: DiscordConfig, now: datetime | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "username": discord.username,
        "embeds": [build_embed(alert, discord, now)],
        "allowed_mentions": {"parse": []},
    }
    if discord.avatar_url:
        payload["avatar_url"] = discord.avatar_url
    return payload


class DiscordWebhookNotifier(Notifier):
    def __init__(self, webhook_url: str, instance: InstanceConfig, discord: DiscordConfig, http: HttpClient) -> None:
        if not is_valid_webhook(webhook_url):
            raise NotifierDisabled(
                f"[{instance.id}] {instance.webhook_env} não parece uma URL de webhook do Discord ({redact(webhook_url)})"
            )
        self.url = webhook_url.strip()
        self.instance = instance
        self.discord = discord
        self.http = http
        http.set_min_interval(self.url, discord.min_interval_seconds)

    def send(self, alert: Alert) -> bool:
        return self._post(build_payload(alert, self.discord))

    def send_test(self) -> bool:
        L = labels(self.instance.locale)
        return self._post(
            {
                "username": self.discord.username,
                "embeds": [
                    {
                        "title": f"[{self.instance.label}] {L['test_title']}",
                        "description": L["test_body"].format(instance=self.instance.id),
                        "color": self.instance.color,
                    }
                ],
                "allowed_mentions": {"parse": []},
            }
        )

    def _post(self, payload: dict[str, Any]) -> bool:
        try:
            self.http.post_json(self.url, payload, params={"wait": "true"})
            return True
        except (NotFoundError, AuthError) as exc:
            raise NotifierDisabled(
                f"[{self.instance.id}] webhook inválido ou apagado ({exc.status}). Gere outro e atualize {self.instance.webhook_env}."
            ) from exc
        except HttpError as exc:
            log.error("[%s] Falha ao enviar para o Discord: %s", self.instance.id, exc)
            return False
