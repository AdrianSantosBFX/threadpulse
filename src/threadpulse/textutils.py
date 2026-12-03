"""Utilitários de texto: normalização, HTML → texto, truncagem, idioma e datas."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

_WS = re.compile(r"\s+")
_PUNCT_MAP = str.maketrans(
    {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"}
)


def normalize(text: str | None) -> str:
    """Minúsculas, sem acentos, aspas/traços padronizados e espaços colapsados.

    É aplicada tanto ao texto do post quanto aos termos da config, então
    ``"configuração"`` casa com ``"configuracao"`` e vice-versa.
    """
    if not text:
        return ""
    text = text.translate(_PUNCT_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _WS.sub(" ", text.casefold()).strip()


class _TextExtractor(HTMLParser):
    _BLOCK = {
        "p", "br", "div", "li", "ul", "ol", "tr", "table", "blockquote", "pre",
        "h1", "h2", "h3", "h4", "h5", "h6",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        self.parts.append(data)


def html_to_text(markup: str | None) -> str:
    """Converte HTML em texto simples, preservando quebras de parágrafo."""
    if not markup:
        return ""
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    lines = (_WS.sub(" ", line).strip() for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def truncate(text: str, limit: int, ellipsis: str = "…") -> str:
    """Corta em ``limit`` caracteres, preferindo terminar numa palavra inteira."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text[: max(limit - len(ellipsis), 0)]
    space = cut.rfind(" ")
    if space >= int(len(cut) * 0.6):
        cut = cut[:space]
    return cut.rstrip(" ,.;:-\n") + ellipsis


_MD_SPECIAL = re.compile(r"([\\*_~`|\[\]])")


def escape_markdown(text: str) -> str:
    """Escapa markdown do Discord (inclusive ``[x](url)``, que viraria link mascarado)."""
    return _MD_SPECIAL.sub(r"\\\1", text)


def quote_block(text: str) -> str:
    """Formata o texto como citação do Discord, neutralizando títulos ``#``."""
    lines = []
    for line in text.splitlines() or [""]:
        line = escape_markdown(line)
        if line.lstrip().startswith("#"):
            line = "\\" + line.lstrip()
        lines.append(f"> {line}" if line else ">")
    return "\n".join(lines)


def parse_iso(value: str | None) -> datetime | None:
    """Lê datas ISO-8601 (com ``Z`` e frações longas) como datetime UTC."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip().replace("Z", "+00:00").replace("z", "+00:00")
    # Python < 3.11 só aceita até 6 dígitos de fração.
    raw = re.sub(r"(\.\d{6})\d+", r"\1", raw)
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def to_iso_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def humanize_age(delta: timedelta, locale: str = "pt") -> str:
    """``timedelta`` → ``"há 2 h 05 min"`` / ``"2 h 05 min ago"``."""
    minutes = max(int(delta.total_seconds()) // 60, 0)
    if minutes < 1:
        return "agora mesmo" if locale == "pt" else "just now"
    hours, mins = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        core = f"{days} d {hours} h"
    elif hours:
        core = f"{hours} h {mins:02d} min"
    else:
        core = f"{mins} min"
    return f"há {core}" if locale == "pt" else f"{core} ago"


# --- Guarda de idioma -------------------------------------------------------
# Não substitui as instâncias separadas por idioma: é só uma rede de segurança
# para buscas globais (ex.: "linktree" aparece em posts de qualquer idioma).
# Palavras ambíguas entre PT e EN (a, e, do, no, me, as...) ficaram de fora.

PT_STOPWORDS = frozenset(
    """de que nao para com uma um os voce voces meu minha meus minhas como mais mas
    isso esse essa este esta tem sou estou alguem preciso quero porque pra pro ja
    muito tambem ate eu ele ela dos das na nas nos em por ou foi ser ter sao vou
    queria gostaria onde quando qual quais seu sua ao aos pelo pela entao aqui
    obrigado agora ainda sobre fazer tenho""".split()
)
EN_STOPWORDS = frozenset(
    """the and is are you your my for with how what this that have has it to of in
    on does can anyone need want looking would should any about from just but not
    be was were will i'm i've don't im dont there their they them which who where
    when why we our been make know get any some really thanks""".split()
)
_TOKEN = re.compile(r"[a-z']+")


def guess_language(normalized_text: str) -> str | None:
    """Palpite barato (``"pt"``/``"en"``) por contagem de stopwords. ``None`` = sem evidência."""
    tokens = _TOKEN.findall(normalized_text)
    pt = sum(1 for t in tokens if t in PT_STOPWORDS)
    en = sum(1 for t in tokens if t in EN_STOPWORDS)
    if pt + en < 3:
        return None
    if pt > en * 1.5:
        return "pt"
    if en > pt * 1.5:
        return "en"
    return None
