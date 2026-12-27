"""Unit tests for the texts of notifications."""
import json
import tempfile
import unittest
from pathlib import Path

from _load import ROOT, load

Texts = load().texts.Texts
FOLDER = ROOT / "panel" / "translations"


class TextsTest(unittest.TestCase):
    def test_language_and_region(self):
        for language in ("nl", "nl-BE"):
            text = Texts.load(FOLDER, language).t("notification_title", name="X")
            self.assertEqual(text, "X bijgewerkt")

    def test_unknown_language_falls_back_to_english(self):
        for language in ("xx", None):
            text = Texts.load(FOLDER, language).t("notification_title", name="X")
            self.assertEqual(text, "X updated")

    def test_empty_value_falls_back_to_english(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "en.json").write_text(json.dumps({"a": "text"}))
            Path(tmp, "de.json").write_text(json.dumps({"a": ""}))
            self.assertEqual(Texts.load(Path(tmp), "de").t("a"), "text")


if __name__ == "__main__":
    unittest.main()
