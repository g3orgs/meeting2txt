"""Credential persistence must keep providers separate and files private."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from api_credentials import key_path, save_api_key, save_openai_key, saved_api_key, saved_openai_key


class ApiCredentialsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "config"
        self.settings = SimpleNamespace(fileName=lambda: str(self.folder / "recorder.ini"))

    def test_roundtrip_replacement_and_removal_keep_other_providers(self):
        save_openai_key(self.settings, "openai-secret")
        for provider in ("server", "text-server"):
            self.assertEqual(saved_api_key(self.settings, provider), "")
            save_api_key(self.settings, provider, f"  {provider}-secret  ")
            self.assertEqual(saved_api_key(self.settings, provider), f"{provider}-secret")
            self.assertEqual(key_path(self.settings, provider).stat().st_mode & 0o777, 0o600)
        save_api_key(self.settings, "text-server", "replacement")
        self.assertEqual(saved_api_key(self.settings, "text-server"), "replacement")
        save_api_key(self.settings, "text-server", " ")
        self.assertFalse(key_path(self.settings, "text-server").exists())
        self.assertEqual(saved_api_key(self.settings, "server"), "server-secret")
        self.assertEqual(saved_openai_key(self.settings), "openai-secret")

    def test_failed_replacement_preserves_key_and_cleans_temporary_file(self):
        save_api_key(self.settings, "server", "original")
        with patch.object(Path, "replace", side_effect=OSError("Cannot replace")):
            with self.assertRaises(OSError):
                save_api_key(self.settings, "server", "replacement")
        self.assertEqual(saved_api_key(self.settings, "server"), "original")
        self.assertEqual(list(self.folder.iterdir()), [key_path(self.settings, "server")])
