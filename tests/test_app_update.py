import io
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app_update


class AppUpdateTest(unittest.TestCase):
    def test_tar_update_extracts_licenses_and_ignores_links(self):
        commit = "a" * 40
        prefix = f"meeting2txt-{commit}/"
        files = {
            "speaker_names.py": b'VERSION = "9.0.0"\n',
            "install.sh": b"exit 0\n",
            "LICENSE": b"license\n",
            "THIRD_PARTY_NOTICES.md": b"notices\n",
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

        def verify_installer(args, *, cwd, check):
            self.assertEqual(args, ["bash", "install.sh"])
            self.assertTrue(check)
            self.assertEqual({path.name: path.read_bytes() for path in Path(cwd).iterdir()}, files)

        with patch.object(app_update, "fetch", return_value=archive.getvalue()) as fetch, \
                patch.object(app_update.subprocess, "run", side_effect=verify_installer) as run:
            app_update.install(commit, "9.0.0")
            self.assertTrue(fetch.call_args.args[0].endswith(f"/{commit}.tar.gz"))
            run.assert_called_once()
