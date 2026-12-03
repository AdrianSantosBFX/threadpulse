from __future__ import annotations

import json
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from threadpulse.config import load_config, parse_config
from threadpulse.http import HttpClient, HttpSettings
from threadpulse.models import Post

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)


def make_response(status: int = 200, body: Any = None, headers: dict[str, str] | None = None, text: str | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    if text is not None:
        resp._content = text.encode("utf-8")
    elif body is not None:
        resp._content = json.dumps(body).encode("utf-8")
    else:
        resp._content = b""
    resp.headers = CaseInsensitiveDict(headers or {})
    resp.encoding = "utf-8"
    return resp


class FakeSession:
    """Sessão falsa: devolve respostas em fila e registra as chamadas."""

    def __init__(self, responses: list[requests.Response | Exception] | None = None) -> None:
        self.queue: deque = deque(responses or [])
        self.calls: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def add(self, *responses: requests.Response | Exception) -> None:
        self.queue.extend(responses)

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):  # noqa: ANN001
        self.calls.append({"method": method, "url": url, "params": params, "json": json, "headers": headers})
        if not self.queue:
            raise AssertionError(f"chamada inesperada: {method} {url}")
        item = self.queue.popleft()
        if isinstance(item, Exception):
            raise item
        item.url = url
        return item


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def fake_session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def http(fake_session: FakeSession, sleeps: list[float]) -> HttpClient:
    return HttpClient(HttpSettings(max_retries=2, backoff_base_seconds=0.01), fake_session, sleep=sleeps.append)


@pytest.fixture
def app_config():
    return load_config(ROOT / "config.yaml")


def minimal_config(**rule_overrides: Any):
    rules = {
        "min_score": 4,
        "must_match": [{"name": "perfil", "weight": 2, "terms": ["streamer", "artista"]}],
        "intent_keywords": {"alternativa ao linktree": 4, "linktree": 2, "site pessoal": 3},
        "signal_keywords": {"?": 1, "alguem recomenda": 2},
        "negative_keywords": ["de graca"],
    }
    rules.update(rule_overrides)
    raw = {
        "version": 1,
        "storage": {"path": "test.db"},
        "instances": [
            {
                "id": "pt-br",
                "label": "PT-BR",
                "language": "pt",
                "webhook_env": "TEST_WEBHOOK_PT",
                "sources": {"bluesky": {"queries": ["linktree"]}},
                "rules": rules,
            }
        ],
    }
    return parse_config(raw)


def make_post(
    body: str = "",
    title: str = "",
    *,
    post_id: str = "p1",
    age_minutes: float = 30,
    now: datetime = NOW,
    **kwargs: Any,
) -> Post:
    return Post(
        id=f"test:{post_id}",
        source="test",
        origin="teste",
        title=title,
        body=body,
        url=f"https://example.com/{post_id}",
        created_at=now - timedelta(minutes=age_minutes),
        **kwargs,
    )
