import io
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app_update


class AppUpdateTest(unittest.TestCase):
    def test_tar_update_extracts_app_and_locale_resources_and_ignores_other_paths(self):
        commit = "a" * 40
        prefix = f"meeting2txt-{commit}/"
        files = {
            "speaker_names.py": b'VERSION = "9.0.0"\n',
            "install.sh": b"exit 0\n",
            "LICENSE": b"license\n",
            "THIRD_PARTY_NOTICES.md": b"notices\n",
            "README.md": b"Read me",
            "ANLEITUNG.md": b"Hilfe",
            "MANUAL.en.md": b"Help",
            "locales/en/language.json": b'{"name":"English"}',
            "locales/en/workers.json": b'{"Modell":"Model"}',
            "locales/en/installer.tsv": b"Modell\tModel",
            "cli_i18n.sh": b"# helper",
            "docs/main-window-en.png": b"English screenshot",
            "docs/hauptfenster.png": b"Deutscher Screenshot",
        }
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as package:
            for name, payload in files.items():
                item = tarfile.TarInfo(prefix + name)
                item.size = len(payload)
                package.addfile(item, io.BytesIO(payload))
            link = tarfile.TarInfo(prefix + "untrusted.py")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            package.addfile(link)
            for name in ("locales/en/extra.py", "docs/arbitrary.png", "locales/../other.json",
                         "locales/en/subdir/catalog.json", "other/locales/en/catalog.json"):
                package.addfile(tarfile.TarInfo(prefix + name))

        def verify_installer(args, *, cwd, check):
            self.assertEqual(args, ["bash", "install.sh"])
            self.assertTrue(check)
            self.assertEqual({str(path.relative_to(cwd)): path.read_bytes()
                              for path in Path(cwd).rglob("*") if path.is_file()}, files)

        with patch.object(app_update, "fetch", return_value=archive.getvalue()) as fetch, \
                patch.object(app_update.subprocess, "run", side_effect=verify_installer) as run:
            app_update.install(commit, "9.0.0")
            self.assertTrue(fetch.call_args.args[0].endswith(f"/{commit}.tar.gz"))
            run.assert_called_once()
