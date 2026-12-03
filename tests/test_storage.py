from datetime import datetime, timedelta, timezone

from threadpulse.storage import Store

from .conftest import make_post


def test_record_and_seen(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        post = make_post("x")
        assert not store.is_seen("pt-br", post.id)
        store.record("pt-br", post, "rejected", 1.0, "motivo")
        assert store.is_seen("pt-br", post.id)
        assert not store.is_seen("en", post.id)  # deduplicação é por instância


def test_notified_is_never_downgraded(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        post = make_post("x")
        store.record("pt-br", post, "notified", 9.0)
        store.record("pt-br", post, "rejected", 1.0, "outra coisa")
        row = store.conn.execute("SELECT status, score FROM posts").fetchone()
        assert (row["status"], row["score"]) == ("notified", 9.0)


def test_readonly_writes_nothing_and_creates_no_file(tmp_path):
    path = tmp_path / "sub" / "db.sqlite"
    with Store(path, readonly=True) as store:
        store.record("pt-br", make_post("x"), "notified", 5)
        store.record_run("2026-12-03T00:00:00+00:00", True, {"fetched": 1})
        assert not store.is_seen("pt-br", "test:p1")
    assert not path.exists()


def test_prune_and_stats(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        store.record("pt-br", make_post("a", post_id="a"), "notified", 7)
        store.record("pt-br", make_post("b", post_id="b"), "rejected", 1)
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
        store.conn.execute("UPDATE posts SET processed_at = ? WHERE post_id = 'test:b'", (old,))
        store.conn.commit()
        assert store.prune(14) == 1
        store.record_run("2026-12-03T00:00:00+00:00", False, {"fetched": 2, "sent": 1})
        stats = store.stats()
        assert stats["per_instance"] == [{"instance_id": "pt-br", "source": "test", "status": "notified", "total": 1}]
        assert stats["runs"][0]["sent"] == 1
        assert stats["recent_alerts"][0]["url"] == "https://example.com/a"
