from threadpulse.collectors import CollectResult, Collector, ReplayCollector
from threadpulse.notifiers import Notifier, NotifierDisabled
from threadpulse.pipeline import Pipeline
from threadpulse.storage import Store

from .conftest import NOW, ROOT, make_post, minimal_config

GOOD = "Sou streamer e quero uma alternativa ao linktree, alguém recomenda?"


class StaticCollector(Collector):
    name = "bluesky"

    def __init__(self, posts, errors=None):  # noqa: ANN001
        self.posts = posts
        self.errors = errors or []
        self.settings = {"enabled": True}

    def collect(self, instance):  # noqa: ANN001
        return CollectResult(list(self.posts), list(self.errors))


class RecordingNotifier(Notifier):
    def __init__(self, outcomes=None):  # noqa: ANN001
        self.outcomes = list(outcomes or [])
        self.sent = []

    def send(self, alert):  # noqa: ANN001
        outcome = self.outcomes.pop(0) if self.outcomes else True
        if isinstance(outcome, Exception):
            raise outcome
        if outcome:
            self.sent.append(alert)
        return outcome


def make_pipeline(tmp_path, posts, notifier, **kw):
    config = minimal_config()
    store = Store(tmp_path / "db.sqlite", readonly=kw.pop("dry_run_store", False))
    pipe = Pipeline(config, {"bluesky": StaticCollector(posts)}, store, lambda inst: notifier, clock=lambda: NOW, **kw)
    return pipe, store


def test_sends_relevant_and_records(tmp_path):
    posts = [
        make_post(GOOD, post_id="good"),
        make_post("sou streamer, alguém faz site pessoal de graça?", post_id="free"),
        make_post(GOOD, post_id="old", age_minutes=24 * 60),
        make_post(GOOD, post_id="good"),  # duplicado na mesma coleta
    ]
    notifier = RecordingNotifier()
    pipe, store = make_pipeline(tmp_path, posts, notifier)
    stats = pipe.run()
    st = stats.instances["pt-br"]
    assert (st.fetched, st.new, st.matched, st.sent) == (3, 3, 1, 1)
    assert store.is_seen("pt-br", "test:good") and store.is_seen("pt-br", "test:free")
    assert not store.is_seen("pt-br", "test:old")  # velho não é gravado

    # segunda execução: nada novo, nada reenviado
    stats = pipe.run()
    assert stats.instances["pt-br"].new == 1 and stats.instances["pt-br"].sent == 0  # só o velho é "novo"
    assert len(notifier.sent) == 1


def test_failed_delivery_is_retried_next_run(tmp_path):
    notifier = RecordingNotifier([False, True])
    pipe, store = make_pipeline(tmp_path, [make_post(GOOD, post_id="x")], notifier)
    assert pipe.run().instances["pt-br"].failed == 1
    assert not store.is_seen("pt-br", "test:x")
    assert pipe.run().instances["pt-br"].sent == 1
    assert store.is_seen("pt-br", "test:x")


def test_disabled_webhook_stops_instance(tmp_path):
    notifier = RecordingNotifier([NotifierDisabled("webhook apagado")])
    posts = [make_post(GOOD, post_id=str(i)) for i in range(3)]
    pipe, _ = make_pipeline(tmp_path, posts, notifier)
    st = pipe.run().instances["pt-br"]
    assert st.sent == 0 and st.failed == 3 and "webhook apagado" in st.errors[0]


def test_max_alerts_defers_lowest_scores(tmp_path):
    posts = [make_post(GOOD, post_id=f"p{i}") for i in range(4)]
    posts.append(make_post("Sou streamer, site pessoal", title="Alternativa ao linktree?", post_id="best"))
    notifier = RecordingNotifier()
    pipe, store = make_pipeline(tmp_path, posts, notifier, max_alerts=2)
    st = pipe.run().instances["pt-br"]
    assert st.sent == 2 and st.deferred == 3
    assert notifier.sent[0].post.id == "test:best"
    assert pipe.run().instances["pt-br"].sent == 2  # o excedente sai na próxima


def test_dry_run_writes_nothing(tmp_path):
    notifier = RecordingNotifier()
    pipe, store = make_pipeline(tmp_path, [make_post(GOOD)], notifier, dry_run=True, dry_run_store=True)
    assert pipe.run().instances["pt-br"].sent == 1
    assert not (tmp_path / "db.sqlite").exists()


def test_collection_failure_flag(tmp_path):
    config = minimal_config()
    with Store(tmp_path / "db.sqlite") as store:
        pipe = Pipeline(config, {"bluesky": StaticCollector([], ["403"])}, store, lambda i: RecordingNotifier(), clock=lambda: NOW)
        assert pipe.run().collection_failed


def test_replay_end_to_end_with_shipped_config(tmp_path, app_config):
    """Os exemplos do repositório produzem exatamente os alertas esperados."""
    notifier = RecordingNotifier()
    with Store(tmp_path / "db.sqlite") as store:
        pipe = Pipeline(
            app_config,
            {"replay": ReplayCollector(ROOT / "examples" / "sample_posts.json", clock=lambda: NOW)},
            store,
            lambda inst: notifier,
            clock=lambda: NOW,
        )
        stats = pipe.run()
    sent = sorted(a.post.id for a in notifier.sent)
    assert sent == ["replay:en-1", "replay:en-2", "replay:pt-1", "replay:pt-2"]
    assert stats.totals["matched"] == 4
