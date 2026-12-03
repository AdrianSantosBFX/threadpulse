import pytest

from threadpulse.config import ConfigError, parse_config

from .conftest import ROOT


def base(**instance_overrides):
    inst = {
        "id": "pt-br",
        "language": "pt-BR",
        "webhook_env": "HOOK_PT",
        "sources": {"bluesky": {"queries": ["linktree"]}},
        "rules": {"must_match": [{"name": "perfil", "terms": ["streamer"]}], "intent_keywords": ["site"]},
    }
    inst.update(instance_overrides)
    return {"version": 1, "instances": [inst]}


def test_shipped_config_is_valid(app_config):
    ids = [i.id for i in app_config.instances]
    assert ids == ["pt-br", "en"]
    pt = app_config.instance("pt-br")
    assert pt.language == "pt" and pt.locale == "pt"
    assert pt.color == 0x22C55E
    assert app_config.collectors["bluesky"]["enabled"] is True
    assert app_config.collectors["reddit"]["enabled"] is False
    # defaults somados às listas da instância
    negatives = {t.raw for t in pt.rules.negatives}
    assert {"crypto", "clt", "de graca"} <= negatives
    assert "automoderator" in pt.rules.blocked_authors
    assert app_config.storage.path == ROOT / "data" / "threadpulse.db"


def test_language_normalized_and_defaults():
    cfg = parse_config(base())
    inst = cfg.instances[0]
    assert inst.language == "pt"
    assert inst.rules.min_score == 5
    assert inst.sources["bluesky"]["lang"] is None


def test_terms_accept_three_formats():
    cfg = parse_config(
        base(rules={
            "must_match": [{"name": "p", "terms": ["streamer"]}],
            "intent_keywords": ["a", {"term": "b", "weight": 3}],
            "signal_keywords": {"?": 2},
        })
    )
    r = cfg.instances[0].rules
    assert [(t.raw, t.weight) for t in r.intent] == [("a", 1.0), ("b", 3.0)]
    assert r.signals[0].weight == 2.0


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"sources": {"twitter": {}}}, "fonte desconhecida"),
        ({"sources": {"bluesky": {"queries": []}}}, "queries"),
        ({"webhook_env": "https://discord.com/api/webhooks/1/x"}, "NOME de uma variável"),
        ({"id": "PT BR"}, "minúsculas"),
        ({"color": "verde"}, "cor hexadecimal"),
        ({"rules": {"intent_keywords": {"... x": 1}}}, "'...'"),
        ({"rules": {"min_score": "alto"}}, "número"),
        ({"rules": {"must_match": [{"name": "p", "terms": []}]}}, "pelo menos um termo"),
    ],
)
def test_errors_point_to_field(overrides, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(base(**overrides))


def test_unknown_keys_warn():
    raw = base()
    raw["instances"][0]["rules"]["min_scroe"] = 3
    cfg = parse_config(raw)
    assert any("min_scroe" in w for w in cfg.warnings)


def test_duplicate_ids():
    raw = base()
    raw["instances"].append(dict(raw["instances"][0]))
    with pytest.raises(ConfigError, match="repetido"):
        parse_config(raw)


def test_collector_settings_validated():
    raw = base()
    raw["collectors"] = {"bluesky": {"limit": 500}}
    with pytest.raises(ConfigError, match="limit"):
        parse_config(raw)


def test_webhook_url_from_env(monkeypatch):
    cfg = parse_config(base())
    assert cfg.instances[0].webhook_url is None
    monkeypatch.setenv("HOOK_PT", " https://discord.com/api/webhooks/1/abc ")
    assert cfg.instances[0].webhook_url == "https://discord.com/api/webhooks/1/abc"
