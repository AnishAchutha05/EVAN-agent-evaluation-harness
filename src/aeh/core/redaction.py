"""Masks API keys so they never reach logs, traces or exported files."""
import re

_PATTERNS = [re.compile(r"sk-[A-Za-z0-9_-]{16,}"), re.compile(r"Bearer [A-Za-z0-9._-]{16,}")]


class Redactor:
    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def register(self, secret: str | None) -> None:
        if secret and len(secret) >= 8:
            self._secrets.add(secret)

    def mask(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "***")
        for p in _PATTERNS:
            text = p.sub("***", text)
        return text


REDACTOR = Redactor()
