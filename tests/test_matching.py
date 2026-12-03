import pytest

from threadpulse.matching import RuleEngine, TermSyntaxError, compile_term
from threadpulse.textutils import guess_language, normalize

from .conftest import NOW, make_post, minimal_config


def search(term: str, text: str, gap: int = 3) -> bool:
    return compile_term(term, gap).search(normalize(text)) is not None


class TestCompileTerm:
    def test_whole_word_only(self):
        assert search("site", "quero um site novo")
        assert not search("site", "meu website caiu")
        assert not search("site", "parasite")

    def test_case_and_accent_insensitive(self):
        assert search("configuracao", "CONFIGURAÇÃO do servidor")
        assert search("configuração", "configuracao do servidor")

    def test_prefix_wildcard(self):
        assert search("stream*", "Streaming todo dia")
        assert search("stream*", "sou streamer")
        assert not search("stream*", "livestream")

    def test_contains_wildcard(self):
        assert search("*stream*", "livestream")

    def test_gap_operator(self):
        assert search("configurar ... servidor", "quero configurar meu novo servidor")
        assert search("configurar ... servidor", "configurar servidor")
        assert not search("configurar ... servidor", "configurar uma coisa muito diferente no servidor", gap=3)

    def test_hyphen_space_equivalence(self):
        assert search("boas vindas", "mensagem de boas-vindas")
        assert search("go live notification", "go-live notification please")

    def test_punctuation_terms(self):
        assert search("?", "alguém ajuda?")
        assert search("[for hire]", "[For Hire] custom bots")
        assert search("what's the best", "What’s the best tool")  # apóstrofo tipográfico

    def test_regex(self):
        assert search(r"re:\bbots?\b", "preciso de bots")
        assert not search(r"re:\bbots?\b", "robotica")

    @pytest.mark.parametrize("bad", ["", "   ", "... servidor", "re:("])
    def test_invalid(self, bad):
        with pytest.raises(TermSyntaxError):
            compile_term(bad)


class TestRuleEngine:
    def engine(self, **overrides):
        inst = minimal_config(**overrides).instances[0]
        return RuleEngine(inst.rules, inst.language)

    def test_accepts_profile_plus_intent(self):
        post = make_post("Sou streamer e procuro uma alternativa ao Linktree, alguém recomenda?")
        result = self.engine().evaluate(post, NOW)
        assert result.accepted, result.rejections
        # "linktree" está dentro de "alternativa ao linktree": não conta duas vezes
        assert [h.term for h in result.intent] == ["alternativa ao linktree"]
        assert result.score == 2 + 4 + 3  # perfil + intenção + sinais (alguem recomenda 2 + ? 1)

    def test_negative_discards_immediately(self):
        post = make_post("Sou artista, alguém faz um site pessoal de graça?")
        result = self.engine().evaluate(post, NOW)
        assert not result.accepted
        assert result.rejected_by.startswith("lista negativa")

    def test_requires_profile_group(self):
        result = self.engine().evaluate(make_post("Alguém recomenda uma alternativa ao linktree?"), NOW)
        assert not result.accepted
        assert any("perfil" in r for r in result.rejections)

    def test_requires_intent(self):
        result = self.engine().evaluate(make_post("Sou streamer, alguém recomenda um teclado?"), NOW)
        assert any("intenção" in r for r in result.rejections)

    def test_min_score(self):
        engine = self.engine(min_score=20)
        result = engine.evaluate(make_post("sou streamer e quero um site pessoal"), NOW)
        assert not result.accepted
        assert any("pontuação" in r for r in result.rejections)

    def test_title_weight(self):
        engine = self.engine()
        in_title = engine.evaluate(make_post("sou streamer", title="Site pessoal"), NOW)
        in_body = engine.evaluate(make_post("sou streamer. site pessoal"), NOW)
        assert in_title.score == in_body.score + 1.5  # 3 × 1.5 − 3

    def test_too_old_flag(self):
        result = self.engine().evaluate(
            make_post("sou streamer, alternativa ao linktree?", age_minutes=13 * 60), NOW
        )
        assert not result.accepted and result.too_old

    def test_skip_replies_and_nsfw(self):
        engine = self.engine()
        text = "sou streamer, alternativa ao linktree?"
        assert not engine.evaluate(make_post(text, is_reply=True), NOW).accepted
        assert not engine.evaluate(make_post(text, nsfw=True), NOW).accepted

    def test_blocked_author_and_flair(self):
        engine = self.engine(blocked_authors=["AutoModerator"], negative_flairs=["For Hire"])
        text = "sou streamer, alternativa ao linktree?"
        assert not engine.evaluate(make_post(text, author="automoderator"), NOW).accepted
        assert not engine.evaluate(make_post(text, flair="For hire"), NOW).accepted

    def test_language_guard(self):
        post = make_post("I am a streamer and I need a site pessoal for my channel, what do you think about it?")
        result = self.engine().evaluate(post, NOW)
        assert any("idioma" in r for r in result.rejections)
        assert self.engine(language_guard=False).evaluate(post, NOW).accepted

    def test_penalties_and_signal_cap(self):
        engine = self.engine(signal_keywords={"?": 5}, signal_cap=2, penalty_keywords={"tutorial": 1})
        result = engine.evaluate(make_post("streamer: tutorial de site pessoal?"), NOW)
        assert result.score == 2 + 3 + 2 - 1

    def test_tier(self):
        result = self.engine().evaluate(make_post("sou streamer, alternativa ao linktree, alguém recomenda?"), NOW)
        assert result.tier == "high"  # 9 >= 2 × 4


def test_guess_language():
    assert guess_language(normalize("Alguém sabe como eu faço pra ter um site?")) == "pt"
    assert guess_language(normalize("Does anyone know how to make a website for my stream?")) == "en"
    assert guess_language(normalize("linktree")) is None
