"""Notificador de terminal — usado no ``--dry-run``. Nada sai da máquina."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import TextIO

from ..i18n import TIER_EMOJI, labels
from ..textutils import humanize_age, truncate
from .base import Alert, Notifier


class ConsoleNotifier(Notifier):
    def __init__(self, stream: TextIO | None = None, snippet_chars: int = 280) -> None:
        self.stream = stream or sys.stdout
        self.snippet_chars = snippet_chars
        self.color = hasattr(self.stream, "isatty") and self.stream.isatty()
        self.sent: list[Alert] = []

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def send(self, alert: Alert) -> bool:
        inst, post, result = alert.instance, alert.post, alert.result
        L = labels(inst.locale)
        age = humanize_age(datetime.now(timezone.utc) - post.created_at, inst.locale)
        lines = [
            self._c("1;36", f"── [{inst.label}] {post.display_title}"),
            f"   {L['origin']}: {post.origin}   {L['posted']}: {age}   "
            f"{L['relevance']}: {TIER_EMOJI[result.tier]} {result.score:g} ({L[result.tier]})",
        ]
        if post.author:
            lines.append(f"   @{post.author}")
        if post.body.strip() and (post.title.strip() or len(post.body.strip()) > 120):
            body = truncate(" ".join(post.body.split()), self.snippet_chars)
            lines.append(self._c("2", f"   “{body}”"))
        for reason in result.reason_lines(L):
            lines.append(f"   • {reason}")
        lines.append(self._c("4", f"   {post.url}"))
        print("\n".join(lines) + "\n", file=self.stream)
        self.sent.append(alert)
        return True
