import pytest

from threadpulse.config import DiscordConfig
from threadpulse.matching import RuleEngine
from threadpulse.notifiers import Alert, DiscordWebhookNotifier, NotifierDisabled, build_payload, is_valid_webhook

from .conftest import NOW, make_post, make_response, minimal_config

HOOK = "https://discord.com/api/webhooks/123/abcDEF-_x"


def alert(body="Sou streamer e quero uma alternativa ao linktree, alguém recomenda?", title="", **kw):
    inst = minimal_config().instances[0]
    post = make_post(body, title, author="ana.bsky.social", author_url="https://bsky.app/profile/ana.bsky.social",
                     metrics={"likes": 3, "replies": 1}, **kw)
    result = RuleEngine(inst.rules, inst.language).evaluate(post, NOW)
    assert result.accepted
    return Alert(inst, post, result)


def test_webhook_validation():
    assert is_valid_webhook(HOOK)
    assert is_valid_webhook("https://discordapp.com/api/webhooks/1/x")
    assert is_valid_webhook("https://ptb.discord.com/api/v10/webhooks/1/x")
    assert not is_valid_webhook("https://evil.com/api/webhooks/1/x")
    assert not is_valid_webhook(None)


def test_embed_content():
    payload = build_payload(alert(), DiscordConfig(), now=NOW)
    assert payload["allowed_mentions"] == {"parse": []}
    embed = payload["embeds"][0]
    assert embed["title"].startswith("[PT-BR] Sou streamer")
    assert embed["url"] == "https://example.com/p1"
    names = [f["name"] for f in embed["fields"]]
    assert names == ["Origem", "Publicado", "Relevância", "Por que casou", "Engajamento", "Ação"]
    fields = {f["name"]: f["value"] for f in embed["fields"]}
    assert fields["Publicado"] == "há 30 min"
    assert "alternativa ao linktree (+4)" in fields["Por que casou"]
    assert fields["Engajamento"] == "3 curtidas · 1 respostas"
    assert fields["Ação"] == "[Abrir e responder manualmente](https://example.com/p1)"
    assert embed["author"]["name"] == "ana.bsky.social"
    assert "description" not in embed  # texto curto sem título já está no título


def test_long_text_is_truncated_and_escaped():
    body = "Sou streamer, alternativa ao linktree? @everyone [clique](https://phish.example) " + "texto " * 2000
    payload = build_payload(alert(body=body, title="**Título** com _markdown_"), DiscordConfig(snippet_chars=300), now=NOW)
    embed = payload["embeds"][0]
    assert len(embed["description"]) < 400
    assert "\\[clique\\]" in embed["description"]
    assert embed["description"].startswith("> ")
    assert len(embed["title"]) <= 256


def test_send_posts_with_wait(http, fake_session):
    fake_session.add(make_response(200, {"id": "1"}))
    notifier = DiscordWebhookNotifier(HOOK, alert().instance, DiscordConfig(), http)
    assert notifier.send(alert())
    call = fake_session.calls[0]
    assert call["method"] == "POST" and call["url"] == HOOK and call["params"] == {"wait": "true"}


def test_429_then_success(http, fake_session, sleeps):
    fake_session.add(make_response(429, {"retry_after": 1.25, "global": False}), make_response(200, {}))
    notifier = DiscordWebhookNotifier(HOOK, alert().instance, DiscordConfig(), http)
    assert notifier.send(alert())
    assert 1.25 in sleeps


def test_deleted_webhook_disables(http, fake_session):
    fake_session.add(make_response(404, {"message": "Unknown Webhook"}))
    notifier = DiscordWebhookNotifier(HOOK, alert().instance, DiscordConfig(), http)
    with pytest.raises(NotifierDisabled) as exc:
        notifier.send(alert())
    assert "abcDEF" not in str(exc.value)


def test_temporary_failure_returns_false(http, fake_session):
    fake_session.add(make_response(400, {"message": "Invalid Form Body"}))
    notifier = DiscordWebhookNotifier(HOOK, alert().instance, DiscordConfig(), http)
    assert notifier.send(alert()) is False


def test_invalid_url_rejected(http):
    with pytest.raises(NotifierDisabled):
        DiscordWebhookNotifier("https://example.com/hook", alert().instance, DiscordConfig(), http)
