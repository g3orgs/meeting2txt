"""Exercise the real installer without network access or system changes."""
import os
import pty
import fcntl
import subprocess
import struct
import sys
import tarfile
import tempfile
import termios
import unittest
from pathlib import Path
from speaker_names import VERSION


INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"


class InstallerTest(unittest.TestCase):
    def test_readme_version_matches_app(self):
        readme = INSTALLER.with_name("README.md").read_text(encoding="utf-8")
        versions = [line for line in readme.splitlines() if line.startswith("**Aktuelle Version:")]
        self.assertEqual(versions, [f"**Aktuelle Version: {VERSION}**"])
        self.assertIn(f"**Current version: {VERSION}**", readme.splitlines())

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="meeting2txt-install-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.data = self.root / "data"
        self.env = {**os.environ, "HOME": str(self.home), "XDG_DATA_HOME": str(self.data),
                    "PATH": f"{self.bin}:/usr/bin:/bin", "NO_COLOR": "1",
                    "XDG_CONFIG_HOME": str(self.home / ".config"), "MEETING2TXT_LANGUAGE": "de"}

        python = self.bin / "python3.13"
        python.write_text("""#!/bin/sh
[ -z "${PYTHONPATH:-}${PYTHONHOME:-}${PYTHONUSERBASE:-}" ] &&
    [ "${PYTHONNOUSERSITE:-}" = 1 ] || exit 43
if [ "$1" = - ]; then exec "$M2T_REAL_PYTHON" "$@"; fi
if [ "$1" = -c ]; then [ "${M2T_FAKE_OLD_PYTHON:-}" != 1 ]; exit; fi
if [ "$1" = --version ]; then
    if [ "${M2T_FAKE_OLD_PYTHON:-}" = 1 ]; then echo 'Python 3.9.0'; else echo 'Python 3.12.0'; fi
    exit 0
fi
if [ "$1" = -m ] && [ "$2" = venv ]; then
    mkdir -p "$3/bin"
    cp "$0" "$3/bin/python"
    exit 0
fi
if [ "$1" = -m ] && [ "$2" = pip ]; then
    sleep .1
    if [ "${M2T_FAKE_FAIL:-}" = whisperx ] && [ "$3" = install ] && [ "$4" = 'whisperx==3.8.6' ]; then
        echo 'Simulierter Paketfehler' >&2
        exit 42
    fi
    exit 0
fi
if [ "${1##*/}" = prepare_models.py ]; then
    [ "${M2T_FAKE_FAIL:-}" != diagnosis ]
    exit
fi
if [ "$1" = meeting2txt.py ]; then exit 0; fi
echo "Unerwarteter Python-Aufruf: $*" >&2
exit 1
""")
        python.chmod(0o755)
        for name in ("python3", "python3.12", "python3.11", "python3.10"):
            (self.bin / name).symlink_to(python)
        ffmpeg = self.bin / "ffmpeg"
        ffmpeg.write_text("""#!/bin/sh
case "$2" in
    -encoders)
        if [ "${M2T_FAKE_MISSING_CODEC:-}" != 1 ] || [ -e "${M2T_FAKE_REPAIRED_FILE:-/nonexistent}" ]; then
            printf ' A....D libopus test\\n'
        fi
        printf ' A....D flac test\\n A....D libmp3lame test\\n A....D libvorbis test\\n'
        # Output larger than a pipe buffer exposed an intermittent SIGPIPE
        # when the installer used grep -q with pipefail.
        i=0
        while [ "$i" -lt 3000 ]; do printf ' V..... filler\\n'; i=$((i + 1)); done
        ;;
    -devices) printf ' DE pulse test\\n' ;;
    *) exit 1 ;;
esac
""")
        ffmpeg.chmod(0o755)
        for name in ("ffplay", "ffprobe", "pactl"):
            path = self.bin / name
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o755)
        sudo = self.bin / "sudo"
        sudo.write_text("""#!/bin/sh
printf '%s\\n' "$*" >> "$M2T_FAKE_SUDO_LOG"
case "$*" in *libavcodec-extra*) touch "$M2T_FAKE_REPAIRED_FILE" ;; esac
exit 0
""")
        sudo.chmod(0o755)

    def run_installer(self, *args):
        return subprocess.run(["bash", str(INSTALLER), *args], env=self.env,
                              capture_output=True, text=True, timeout=15)

    def test_success_progress_and_check(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"meeting2txt {VERSION} · Einrichtung", result.stdout)
        self.assertRegex(result.stdout, r"\[1/8\] ● OK · Systemprogramme prüfen\n")
        self.assertIn("[8/8] ● OK · Start und Diagnose", result.stdout)
        self.assertNotIn("OK · Sprachmodelle laden", result.stdout)
        self.assertIn("Beim ersten Start", result.stdout)
        self.assertIn("Fertig.", result.stdout)
        log = (self.data / "meeting2txt/install.log").read_text()
        self.assertIn("Installation gestartet", log)
        self.assertIn("Audio und Python prüfen", log)
        self.assertTrue((self.data / "meeting2txt/app/install.sh").exists())
        self.assertTrue((self.data / "meeting2txt/app/ANLEITUNG.md").exists())
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "MANUAL.en.md",
                     "cli_i18n.sh", "i18n.py", "docs/main-window-en.png", "locales/en/settings.json",
                     "recording_table.py", "processing_plan.py", "result_status.py",
                     "prompt_profiles.py", "prompt_profiles_dialog.py", "locales/en/profiles.json",
                     "power_inhibitor.py", "locales/en/power.json", "locales/en/live_audio.json",
                     "performance_settings.py", "cpu_benchmark.py", "locales/en/performance.json",
                     "locales/en/recording_table.json", "locales/en/plan.json"):
            self.assertEqual((self.data / "meeting2txt/app" / name).read_bytes(),
                             (INSTALLER.parent / name).read_bytes())
        self.assertTrue(os.access(self.data / "meeting2txt/app/install.sh", os.X_OK))
        self.assertTrue(os.access(self.data / "meeting2txt/app/uninstall.sh", os.X_OK))
        self.assertTrue((self.home / ".local/bin/meeting2txt").is_symlink())
        check = self.run_installer("--check")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("OK · WhisperX-Laufzeitumgebung", check.stdout)
        self.assertIn(f"OK · Installierte Version: {VERSION}", check.stdout)
        self.assertNotIn("\x1b[", result.stdout)

    def test_english_progress_checks_and_language_precedence(self):
        self.env.pop("MEETING2TXT_LANGUAGE")
        self.env["LC_ALL"] = "C"
        config = Path(self.env["XDG_CONFIG_HOME"]) / "meeting2txt/recorder.conf"
        config.parent.mkdir(parents=True)
        config.write_text("[General]\nlanguage=en\n")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("[1/8] ● OK · Check system tools", result.stdout)
        self.assertIn("[8/8] ● OK · Launcher and diagnostics", result.stdout)
        self.assertIn("Done.", result.stdout)
        self.assertIn("Installation started", (self.data / "meeting2txt/install.log").read_text())
        check = self.run_installer("--check")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("OK · WhisperX runtime", check.stdout)
        self.env["MEETING2TXT_LANGUAGE"] = "de"
        self.assertIn("Systemprogramme prüfen", self.run_installer("--dry-run").stdout)

    def test_version_and_mismatched_installation(self):
        version = self.run_installer("--version")
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), f"meeting2txt {VERSION}")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = self.data / "meeting2txt/app/speaker_names.py"
        installed.write_text(installed.read_text().replace(f'VERSION = "{VERSION}"', 'VERSION = "0.0.0"'))
        check = self.run_installer("--check")
        self.assertEqual(check.returncode, 1)
        self.assertIn(f"Installierte Version: 0.0.0. Paketversion: {VERSION}.", check.stderr)

    def test_isolates_existing_environments_from_user_packages(self):
        self.env.update(PYTHONPATH="/alte/pakete", PYTHONHOME="/altes/python",
                        PYTHONUSERBASE="/andere/pakete")
        for name in ("venv", "whisperx-env"):
            directory = self.data / "meeting2txt" / name
            (directory / "bin").mkdir(parents=True)
            (directory / "bin/python").symlink_to(self.bin / "python3.12")
            (directory / "pyvenv.cfg").write_text("include-system-site-packages = true\n")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in ("venv", "whisperx-env"):
            config = self.data / "meeting2txt" / name / "pyvenv.cfg"
            self.assertEqual(config.read_text(), "include-system-site-packages = false\n")
        start = subprocess.run([str(self.home / ".local/bin/meeting2txt")], env=self.env,
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(start.returncode, 0, start.stdout + start.stderr)

    def test_terminal_uses_colors_and_leaves_cursor_at_bottom(self):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        env = {key: value for key, value in self.env.items() if key != "NO_COLOR"}
        env["TERM"] = "xterm"
        try:
            process = subprocess.Popen(["bash", str(INSTALLER)], env=env, stdin=slave,
                                       stdout=slave, stderr=slave)
            os.close(slave)
            output = bytearray()
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)
            self.assertEqual(process.wait(timeout=15), 0, output.decode(errors="replace"))
            self.assertIn(b"\x1b[32m", output)
            self.assertNotIn(b"\x1b[6;30r", output)
            self.assertNotIn(b"\x1b[5;1H", output)
            self.assertIn(b"[8/8]", output)
        finally:
            os.close(master)
            if process.poll() is None:
                process.kill()
                process.wait()

    def test_failed_download_keeps_log_and_reports_error(self):
        self.env["M2T_FAKE_FAIL"] = "whisperx"
        result = self.run_installer()
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        self.assertIn("FEHLER · WhisperX installieren fehlgeschlagen", result.stderr)
        self.assertIn("Simulierter Paketfehler", result.stderr)
        self.assertNotIn("Fertig.", result.stdout)
        self.assertIn("Simulierter Paketfehler", (self.data / "meeting2txt/install.log").read_text())

    def test_failed_update_keeps_previous_application(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = self.data / "meeting2txt/app"
        (installed / "speaker_names.py").write_text('VERSION = "4.0.1"\n')
        (installed / "meeting2txt.py").write_text("# previous app\n")
        for failure in ("whisperx", "diagnosis"):
            with self.subTest(failure=failure):
                self.env["M2T_FAKE_FAIL"] = failure
                result = self.run_installer()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((installed / "speaker_names.py").read_text(), 'VERSION = "4.0.1"\n')
                self.assertEqual((installed / "meeting2txt.py").read_text(), "# previous app\n")
                self.assertEqual(list(installed.parent.glob(".update-*")), [])
        self.env.pop("M2T_FAKE_FAIL", None)
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'VERSION = "{VERSION}"', (installed / "speaker_names.py").read_text())
        self.assertEqual((installed / "meeting2txt.py").read_bytes(),
                         INSTALLER.with_name("meeting2txt.py").read_bytes())
        desktop_entry = self.data / "applications/io.github.g3orgs.meeting2txt.desktop"
        self.assertIn(f"Icon={installed / 'meeting2txt.svg'}", desktop_entry.read_text())
        self.assertTrue((installed / "meeting2txt.svg").is_file())

    def test_legacy_update_restores_files_missing_from_the_archive(self):
        from shutil import copyfile

        source = self.root / "legacy-update"
        source.mkdir()
        # Pre-4.0.19 updaters extracted only these files and skipped subdirectories.
        for pattern in ("*.py", "*.svg", "install.sh", "start.sh", "uninstall.sh", "requirements.txt", "ANLEITUNG.md"):
            for file in INSTALLER.parent.glob(pattern):
                copyfile(file, source / file.name)
        archive = self.root / "release.tar.gz"
        with tarfile.open(archive, "w:gz") as release:
            for name in ("locales", "docs", "cli_i18n.sh", "LICENSE", "THIRD_PARTY_NOTICES.md",
                         "MANUAL.en.md", "README.md", "ANLEITUNG.md", "speaker_names.py"):
                release.add(INSTALLER.with_name(name), arcname=f"meeting2txt-{VERSION}/{name}")
        self.env.update(M2T_FIXTURE=str(archive), M2T_REAL_PYTHON=sys.executable)
        curl = self.bin / "curl"
        expected = f"https://github.com/g3orgs/meeting2txt/releases/download/v{VERSION}/meeting2txt-{VERSION}.tar.gz"
        curl.write_text(f"""#!/bin/sh
[ "$4" = "{expected}" ] && [ "$5" = -o ] || exit 44
cp "$M2T_FIXTURE" "$6"
""")
        curl.chmod(0o755)
        result = subprocess.run(["bash", str(source / "install.sh")], env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "MANUAL.en.md",
                     "cli_i18n.sh", "i18n.py", "docs/main-window-en.png", "locales/en/settings.json"):
            self.assertEqual((self.data / "meeting2txt/app" / name).read_bytes(),
                             (INSTALLER.parent / name).read_bytes())

    def test_failed_activation_restores_previous_application(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = self.data / "meeting2txt/app"
        (installed / "speaker_names.py").write_text('VERSION = "4.0.1"\n')
        mv = self.bin / "mv"
        mv.write_text("""#!/bin/sh
case "$3" in
    */.update-*/app) exit 45 ;;
esac
exec /usr/bin/mv "$@"
""")
        mv.chmod(0o755)
        result = self.run_installer()
        self.assertEqual(result.returncode, 45, result.stdout + result.stderr)
        self.assertEqual((installed / "speaker_names.py").read_text(), 'VERSION = "4.0.1"\n')
        self.assertEqual(list(installed.parent.glob(".update-*")), [])

    def test_missing_encoder_is_installed_before_continuing(self):
        repaired = self.root / "ffmpeg-repaired"
        sudo_log = self.root / "sudo.log"
        self.env.update(M2T_FAKE_MISSING_CODEC="1", M2T_FAKE_REPAIRED_FILE=str(repaired),
                        M2T_FAKE_SUDO_LOG=str(sudo_log))
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(repaired.exists())
        self.assertIn("libavcodec-extra", sudo_log.read_text())
        self.assertIn("[8/8] ● OK · Start und Diagnose", result.stdout)

    def test_unsupported_python_reports_found_version_and_distribution(self):
        apt_cache = self.bin / "apt-cache"
        apt_cache.write_text("#!/bin/sh\nexit 1\n")
        apt_cache.chmod(0o755)
        self.env["M2T_FAKE_OLD_PYTHON"] = "1"
        curl = self.bin / "curl"
        curl.write_text("#!/bin/sh\necho 'Simulierter Downloadfehler' >&2\nexit 1\n")
        curl.chmod(0o755)
        self.env["M2T_FAKE_SUDO_LOG"] = str(self.root / "sudo.log")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Python 3.9.0", result.stderr)
        self.assertIn("Distribution:", result.stderr)
        self.assertIn("command -v python3", result.stderr)
        log = (self.data / "meeting2txt/install.log").read_text()
        self.assertIn("Python 3.9.0", log)
        self.assertIn("FEHLER · Audio und Python prüfen", log)

    def test_managed_python_fallback(self):
        (self.bin / "apt-cache").write_text("#!/bin/sh\nexit 1\n")
        (self.bin / "apt-cache").chmod(0o755)
        self.env.update(M2T_FAKE_OLD_PYTHON="1", M2T_FAKE_SUDO_LOG=str(self.root / "sudo.log"))
        curl = self.bin / "curl"
        curl.write_text("""#!/bin/sh
while [ "$#" -gt 0 ]; do
    if [ "$1" = -o ]; then shift; output=$1; fi
    shift
done
cat > "$output" <<'SCRIPT'
#!/bin/sh
mkdir -p "$UV_UNMANAGED_INSTALL"
cat > "$UV_UNMANAGED_INSTALL/uv" <<'UV'
#!/bin/sh
if [ "$1" = python ] && [ "$2" = install ]; then
    mkdir -p "$UV_PYTHON_BIN_DIR"
    cp "$M2T_FAKE_GOOD_PYTHON" "$UV_PYTHON_BIN_DIR/python3.12"
elif [ "$1" = venv ]; then
    while [ "$#" -gt 1 ]; do shift; done
    mkdir -p "$1/bin"
    cp "$M2T_FAKE_GOOD_PYTHON" "$1/bin/python"
else exit 1; fi
UV
chmod +x "$UV_UNMANAGED_INSTALL/uv"
SCRIPT
""")
        curl.chmod(0o755)
        good = self.root / "good-python"
        good.write_text((self.bin / "python3.13").read_text())
        good.chmod(0o755)
        self.env["M2T_FAKE_GOOD_PYTHON"] = str(good)
        # The regular fake Python reads this variable; the managed copy must ignore it.
        good.write_text(good.read_text().replace('"${M2T_FAKE_OLD_PYTHON:-}"', '"${M2T_FAKE_MANAGED_OLD:-}"'))
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Python 3.12 wird im Benutzerverzeichnis installiert", result.stdout)
        self.assertTrue((self.data / "meeting2txt/python-bin/python3.12").exists())
        self.assertIn("[8/8] ● OK · Start und Diagnose", result.stdout)


if __name__ == "__main__":
    unittest.main()
