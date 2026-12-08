"""The uninstaller may remove only listed app files and model caches."""
import os
import pty
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "uninstall.sh"


class UninstallerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="meeting2txt-uninstall-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.script = self.root / "uninstall.sh"
        shutil.copyfile(SCRIPT, self.script)
        self.script.chmod(0o755)
        shutil.copyfile(SCRIPT.with_name("cli_i18n.sh"), self.root / "cli_i18n.sh")
        locale_dir = self.root / "locales/en"
        locale_dir.mkdir(parents=True)
        shutil.copyfile(SCRIPT.parent / "locales/en/installer.tsv", locale_dir / "installer.tsv")
        self.home = self.root / "home"
        self.home.mkdir()
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.cache = self.root / "cache"
        self.env = {**os.environ, "HOME": str(self.home), "XDG_DATA_HOME": str(self.data),
                    "XDG_CONFIG_HOME": str(self.config), "XDG_CACHE_HOME": str(self.cache),
                    "NO_COLOR": "1", "MEETING2TXT_LANGUAGE": "de"}
        self.app = self.data / "meeting2txt/app"
        self.app.mkdir(parents=True)
        (self.app / "start.sh").write_text("app")
        self.settings = self.config / "meeting2txt/recorder.conf"
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text("settings")
        self.credentials = [self.settings.with_name(name) for name in
                            ("openai-api-key", "server-api-key", "text-server-api-key")]
        for credential in self.credentials:
            credential.write_text("test-secret")
        self.model = self.cache / "huggingface/hub/models--Systran--faster-whisper-small"
        self.model.mkdir(parents=True)
        self.other_model = self.cache / "huggingface/hub/models--Other--shared"
        self.other_model.mkdir(parents=True)
        self.launcher = self.home / ".local/bin/meeting2txt"
        self.launcher.parent.mkdir(parents=True)
        self.launcher.symlink_to(self.app / "start.sh")
        self.project = self.root / "Projekt/Aufnahme.opus"
        self.project.parent.mkdir()
        self.project.write_bytes(b"recording")

    def run_script(self, *args):
        return subprocess.run([str(self.script), *args], env=self.env,
                              capture_output=True, text=True, timeout=5)

    def test_preview_and_full_removal_preserve_project_and_other_models(self):
        preview = self.run_script("--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertTrue(self.app.exists() and self.launcher.is_symlink())
        self.assertTrue(all(path.exists() for path in self.credentials))
        removed = self.run_script("--yes")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertFalse(self.app.exists() or self.settings.exists() or self.model.exists())
        self.assertTrue(all(not path.exists() for path in self.credentials))
        self.assertFalse(self.launcher.exists() or self.launcher.is_symlink())
        self.assertTrue(self.project.exists() and self.other_model.exists())

    def test_english_uninstall_preview_and_noninteractive_confirmation(self):
        self.env["MEETING2TXT_LANGUAGE"] = "en"
        preview = self.run_script("--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("Launcher link:", preview.stdout)
        self.assertIn("Preview complete.", preview.stdout)
        result = self.run_script()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Without a terminal, use --yes or --dry-run.", result.stderr)
        self.assertTrue(self.app.exists() and self.model.exists())
        removed = self.run_script("--yes")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIn("Uninstall complete.", removed.stdout)
        self.assertFalse(self.app.exists() or self.model.exists())

    def test_interactive_confirmation_matches_the_displayed_language(self):
        for language, answer, expected in (("en", "DEINSTALLIEREN", "UNINSTALL"),
                                           ("de", "UNINSTALL", "DEINSTALLIEREN"),
                                           ("en", "UNINSTALL", "UNINSTALL")):
            with self.subTest(language=language, answer=answer):
                self.env["MEETING2TXT_LANGUAGE"] = language
                master, slave = pty.openpty()
                try:
                    os.write(master, (answer + "\n").encode())
                    result = subprocess.run([str(self.script)], env=self.env, stdin=slave,
                                            capture_output=True, text=True, timeout=5)
                finally:
                    os.close(slave)
                    os.close(master)
                self.assertIn(expected, result.stderr)
                self.assertEqual(result.returncode, 0 if answer == expected else 1)
                self.assertEqual(self.app.exists(), answer != expected)

    def test_keep_models_and_foreign_launcher(self):
        self.launcher.unlink()
        self.launcher.symlink_to(self.root / "foreign-start.sh")
        result = self.run_script("--keep-models", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.model.exists() and self.launcher.is_symlink())
        self.assertFalse(self.app.exists())

    def test_selected_model_cache_is_cleaned(self):
        selected_cache = self.root / "external cache"
        selected_model = selected_cache / "models--Systran--faster-whisper-small"
        selected_model.mkdir(parents=True)
        (self.settings).write_text("[models]\nhf_hub_cache=" + str(selected_cache) + "\n")
        result = self.run_script("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(selected_model.exists())


if __name__ == "__main__":
    unittest.main()
