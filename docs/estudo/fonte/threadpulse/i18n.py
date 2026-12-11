"""Rótulos dos alertas por idioma da instância."""

from __future__ import annotations

LABELS: dict[str, dict[str, str]] = {
    "pt": {
        "origin": "Origem",
        "posted": "Publicado",
        "relevance": "Relevância",
        "why": "Por que casou",
        "engagement": "Engajamento",
        "action": "Ação",
        "open": "Abrir e responder manualmente",
        "intent": "intenção",
        "signals": "sinais",
        "penalties": "penalidades",
        "high": "alta",
        "medium": "média",
        "base": "base",
        "footer": "ThreadPulse · {instance} · só escuta — a resposta é sua",
        "likes": "curtidas",
        "replies": "respostas",
        "reposts": "reposts",
        "score": "votos",
        "comments": "comentários",
        "test_title": "Teste de webhook do ThreadPulse",
        "test_body": "Se você está vendo isto, o canal da instância {instance} está configurado.",
    },
    "en": {
        "origin": "Source",
        "posted": "Posted",
        "relevance": "Relevance",
        "why": "Why it matched",
        "engagement": "Engagement",
        "action": "Action",
        "open": "Open and reply manually",
        "intent": "intent",
        "signals": "signals",
        "penalties": "penalties",
        "high": "high",
        "medium": "medium",
        "base": "base",
        "footer": "ThreadPulse · {instance} · listen-only — you write the reply",
        "likes": "likes",
        "replies": "replies",
        "reposts": "reposts",
        "score": "upvotes",
        "comments": "comments",
        "test_title": "ThreadPulse webhook test",
        "test_body": "If you can see this, the {instance} channel is wired up.",
    },
}

TIER_EMOJI = {"high": "🔥", "medium": "⚡", "base": "•"}


def labels(locale: str) -> dict[str, str]:
    return LABELS.get(locale, LABELS["en"])
