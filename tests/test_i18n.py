"""Catalog coverage and extension contract shared by the GUI and its workers."""
import ast
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from string import Formatter
from unittest.mock import patch

import i18n

ROOT = Path(__file__).resolve().parents[1]
PRINTF = re.compile(r"%(?:[-+ 0#]*\d*(?:\.\d+)?)?[sdifq%]")


def fields(template):
    return sorted((key, spec, conv or "") for _, key, spec, conv in Formatter().parse(template)
                  if key is not None)


class CatalogTest(unittest.TestCase):
    def test_english_covers_source_templates_and_preserves_format_arguments(self):
        english = {}
        for file in sorted((ROOT / "locales/en").glob("*.json")):
            if file.name == "language.json":
                continue
            for source, translation in json.loads(file.read_text(encoding="utf-8")).items():
                with self.subTest(file=file.name, source=source):
                    self.assertTrue(translation.strip())
                    self.assertEqual(fields(source), fields(translation))
                    self.assertEqual(PRINTF.findall(source), PRINTF.findall(translation))
                    self.assertEqual(english.setdefault(source, translation), translation)

        for file in ROOT.glob("*.py"):
            tree = ast.parse(file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                method = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if method not in {"tr", "WorkerMessage", "set_status", "show_status", "set_update_status"}:
                    continue
                first = node.args[0]
                candidates = [first.body, first.orelse] if isinstance(first, ast.IfExp) else [first]
                for arg in candidates:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value:
                        with self.subTest(file=file.name, line=node.lineno, key=arg.value):
                            if any(literal.strip() for literal, *_ in Formatter().parse(arg.value)):
                                self.assertTrue(arg.value in english, f"Missing English entry for {arg.value!r}")

    def test_cli_catalog_preserves_printf_arguments(self):
        table = (ROOT / "locales/en/installer.tsv").read_text(encoding="utf-8")
        for line in table.splitlines():
            source, translation = line.split("\t")
            self.assertTrue(translation.strip())
            self.assertEqual(PRINTF.findall(source), PRINTF.findall(translation), source)

    def test_new_language_works_from_a_directory_without_code_changes(self):
        previous = i18n.get_language()
        self.addCleanup(i18n.set_language, previous)
        with tempfile.TemporaryDirectory() as directory, patch.object(i18n, "LOCALES", Path(directory)):
            catalog = Path(directory) / "fr"
            catalog.mkdir()
            (catalog / "language.json").write_text('{"name": "Français"}', encoding="utf-8")
            (catalog / "example.json").write_text('{"Datei {name}": "Fichier {name}"}', encoding="utf-8")
            self.assertEqual(i18n.available_languages(), {"de": "Deutsch", "fr": "Français"})
            i18n.set_language("fr")
            self.assertEqual(i18n.tr("Datei {name}", name="Sprache {1}"), "Fichier Sprache {1}")
            self.assertEqual(i18n.tr("Fehlender Text"), "Fehlender Text")
            self.assertEqual(os.environ[i18n.ENV_LANGUAGE], "fr")
            i18n.set_language("unavailable")
            self.assertEqual(i18n.get_language(), "de")
