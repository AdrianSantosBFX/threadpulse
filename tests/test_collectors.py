import json
from datetime import datetime, timezone
from pathlib import Path

from threadpulse.collectors import BlueskyCollector, RedditCollector, ReplayCollector
from threadpulse.config import parse_config

from .conftest import FIXTURES, NOW, ROOT, make_response

BSKY_SETTINGS = BlueskyCollector.validate_settings({"request_interval_seconds": 0})


def bsky_instance():
    return parse_config({
        "instances": [{
            "id": "pt-br", "language": "pt", "webhook_env": "H",
            "sources": {"bluesky": {"queries": ["linktree", "site pessoal"]}},
            "rules": {"intent_keywords": ["linktree"], "max_age_hours": 6},
        }]
    }).instances[0]


def search_payload():
    return json.loads((FIXTURES / "bluesky_search.json").read_text(encoding="utf-8"))


class TestBluesky:
    def test_parse_post_view(self, http):
        c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="", app_password="")
        posts = [c.parse_post(v, "linktree") for v in search_payload()["posts"]]
        first, reply, future = posts
        assert first.id == "bluesky:at://did:plc:abc123/app.bsky.feed.post/3lxyzabc111"
        assert first.url == "https://bsky.app/profile/ana.desenha.bsky.social/post/3lxyzabc111"
        assert first.created_at == datetime(2026, 12, 3, 19, 30, 0, 123456, tzinfo=timezone.utc)
        assert first.metrics == {"likes": 5, "replies": 2, "reposts": 0}
        assert first.langs == ("pt",) and first.title == ""
        assert first.display_title.startswith("Sou ilustradora")
        assert reply.is_reply
        # createdAt no futuro → usa indexedAt; label "sexual" → nsfw
        assert future.created_at == datetime(2026, 12, 3, 19, 50, tzinfo=timezone.utc)
        assert future.nsfw

    def test_anonymous_search_params(self, http, fake_session):
        fake_session.add(make_response(200, search_payload()), make_response(200, {"posts": []}))
        c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="", app_password="")
        result = c.collect(bsky_instance())
        assert len(result.posts) == 3 and not result.errors
        call = fake_session.calls[0]
        assert call["url"] == "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts"
        assert call["params"] == {"q": "linktree", "sort": "latest", "limit": 50, "since": "2026-12-03T14:00:00Z", "lang": "pt"}
        assert call["headers"] is None

    def test_anonymous_403_explains_and_stops(self, http, fake_session):
        fake_session.add(make_response(403, text="<html>forbidden</html>"))
        c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="", app_password="")
        result = c.collect(bsky_instance())
        assert len(fake_session.calls) == 1  # não tenta a segunda busca
        assert "BLUESKY_APP_PASSWORD" in result.errors[0]
        assert c.collect(bsky_instance()).posts == []  # desligado no resto da execução

    def test_app_password_login_once_and_bearer(self, http, fake_session):
        fake_session.add(
            make_response(200, {"accessJwt": "A1", "refreshJwt": "R1", "handle": "eu.bsky.social"}),
            make_response(200, search_payload()),
            make_response(200, {"posts": []}),
        )
        c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="eu.bsky.social", app_password="app-pass")
        assert c.uses_auth
        c.collect(bsky_instance())
        login, s1, s2 = fake_session.calls
        assert login["url"] == "https://bsky.social/xrpc/com.atproto.server.createSession"
        assert login["json"] == {"identifier": "eu.bsky.social", "password": "app-pass"}
        assert s1["url"] == "https://bsky.social/xrpc/app.bsky.feed.searchPosts"
        assert s1["headers"] == {"Authorization": "Bearer A1"} == s2["headers"]

    def test_expired_token_refreshes(self, http, fake_session):
        fake_session.add(
            make_response(200, {"accessJwt": "A1", "refreshJwt": "R1"}),
            make_response(400, {"error": "ExpiredToken", "message": "Token has expired"}),
            make_response(200, {"accessJwt": "A2", "refreshJwt": "R2"}),
            make_response(200, {"posts": []}),
            make_response(200, {"posts": []}),
        )
        c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="eu", app_password="p")
        result = c.collect(bsky_instance())
        assert not result.errors
        refresh = fake_session.calls[2]
        assert refresh["url"].endswith("com.atproto.server.refreshSession")
        assert refresh["headers"] == {"Authorization": "Bearer R1"}
        assert fake_session.calls[3]["headers"] == {"Authorization": "Bearer A2"}

    def test_lang_any_disables_filter(self, http, fake_session):
        inst = parse_config({"instances": [{
            "id": "x", "language": "pt", "webhook_env": "H",
            "sources": {"bluesky": {"queries": ["a"], "lang": "any"}},
        }]}).instances[0]
        fake_session.add(make_response(200, {"posts": []}))
        BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="", app_password="").collect(inst)
        assert "lang" not in fake_session.calls[0]["params"]


def reddit_instance(mode="rss"):
    cfg = parse_config({
        "collectors": {"reddit": {"enabled": True, "mode": mode, "subreddits_per_request": 2}},
        "instances": [{
            "id": "en", "language": "en", "webhook_env": "H",
            "sources": {"reddit": {"subreddits": ["r/Twitch", "NewTubers", "IndieDev"], "searches": ["linktree", {"query": "bot", "subreddit": "discordapp"}]}},
        }],
    })
    return cfg, cfg.instances[0]


class TestReddit:
    def test_build_requests_groups_subreddits(self, http):
        cfg, inst = reddit_instance("json")
        c = RedditCollector(http, cfg.collectors["reddit"])
        reqs = c.build_requests(inst.sources["reddit"])
        urls = [r[1] for r in reqs]
        assert urls == [
            "https://www.reddit.com/r/Twitch+NewTubers/new.json",
            "https://www.reddit.com/r/IndieDev/new.json",
            "https://www.reddit.com/search.json",
            "https://www.reddit.com/r/discordapp/search.json",
        ]
        assert reqs[3][2]["restrict_sr"] == 1 and reqs[0][2]["raw_json"] == 1

    def test_parse_rss(self, http):
        cfg, _ = reddit_instance()
        c = RedditCollector(http, cfg.collectors["reddit"])
        posts = c.parse_rss((FIXTURES / "reddit_new.rss").read_text(encoding="utf-8"), "r/Twitch")
        assert [p.id for p in posts] == ["reddit:t3_1abcde", "reddit:t3_2fghij"]
        first = posts[0]
        assert first.title == "Need a linktree alternative for my stream"
        assert first.body == "Small streamer here. Is there a linktree alternative that looks better?"
        assert first.author == "pixelfox" and first.origin == "r/Twitch"
        assert first.created_at == datetime(2026, 12, 3, 19, 30, tzinfo=timezone.utc)

    def test_parse_json_skips_stickied(self, http):
        cfg, _ = reddit_instance("json")
        c = RedditCollector(http, cfg.collectors["reddit"])
        posts = c.parse_json(json.loads((FIXTURES / "reddit_new.json").read_text()), "r/IndieDev")
        assert len(posts) == 1
        p = posts[0]
        assert p.id == "reddit:t3_1abcde"
        assert p.url == "https://www.reddit.com/r/IndieDev/comments/1abcde/need_a_website/"
        assert p.metrics == {"score": 12, "comments": 5} and p.flair == "Question"
        assert p.created_at == datetime(2026, 12, 3, 19, 30, tzinfo=timezone.utc)

    def test_403_stops_collector_with_hint(self, http, fake_session):
        cfg, inst = reddit_instance()
        fake_session.add(make_response(403, text="<html>blocked</html>"))
        c = RedditCollector(http, cfg.collectors["reddit"])
        result = c.collect(inst)
        assert len(fake_session.calls) == 1
        assert "fechou o acesso sem login" in result.errors[0]

    def test_cache_shared_between_instances(self, http, fake_session):
        cfg, inst = reddit_instance()
        rss = (FIXTURES / "reddit_new.rss").read_text(encoding="utf-8")
        empty = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        fake_session.add(*[make_response(200, text=t) for t in (rss, empty, empty, empty)])
        c = RedditCollector(http, cfg.collectors["reddit"])
        first = c.collect(inst)
        second = c.collect(inst)  # tudo do cache: nenhuma chamada nova
        assert len(fake_session.calls) == 4
        assert [p.id for p in first.posts] == [p.id for p in second.posts]


def test_replay_collector_filters_by_instance(app_config):
    c = ReplayCollector(ROOT / "examples" / "sample_posts.json", clock=lambda: NOW)
    pt = c.collect(app_config.instance("pt-br")).posts
    en = c.collect(app_config.instance("en")).posts
    assert len(pt) == 6 and len(en) == 5
    assert all(p.created_at <= NOW for p in pt)


def test_bluesky_network_failure_stops_early(http, fake_session):
    import requests

    fake_session.add(*[requests.ConnectionError("offline")] * 3)
    c = BlueskyCollector(http, BSKY_SETTINGS, clock=lambda: NOW, handle="", app_password="")
    result = c.collect(bsky_instance())
    assert len(fake_session.calls) == 3  # 1 busca × (1 + 2 retries); a 2ª busca nem é tentada
    assert "falha de rede" in result.errors[0]
