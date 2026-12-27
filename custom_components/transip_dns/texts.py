"""Texts the integration itself sends, such as notifications.

They live in the same flat language files as the panel. No Home Assistant
imports, so this can be unit tested on its own.
"""
from __future__ import annotations

import json
from pathlib import Path

BASE_LANGUAGE = "en"


class Texts:
    """The strings of one language, falling back to English per key."""

    def __init__(self, strings: dict[str, str]) -> None:
        self._strings = strings

    @classmethod
    def load(cls, folder: Path, language: str | None) -> Texts:
        """Read the language files (blocking, run in executor)."""
        strings: dict[str, str] = {}
        for name in (BASE_LANGUAGE, (language or BASE_LANGUAGE).split("-")[0]):
            path = folder / f"{name}.json"
            if path.is_file():
                translated = json.loads(path.read_text(encoding="utf-8"))
                # A freshly scaffolded language file has empty values.
                strings.update({k: v for k, v in translated.items() if v})
        return cls(strings)

    def t(self, key: str, **values: str) -> str:
        """Return the text for ``key`` with its {placeholders} filled in."""
        text = self._strings.get(key, key)
        for name, value in values.items():
            text = text.replace(f"{{{name}}}", value)
        return text
