"""Check the upstream version and run the project's installer in a terminal."""
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen

from i18n import tr


REPOSITORY = "g3orgs/meeting2txt"
REPO_URL = f"https://github.com/{REPOSITORY}"
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION_LINE = re.compile(rb'^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$', re.MULTILINE)


def fetch(url, limit):
    with urlopen(Request(url, headers={"User-Agent": "meeting2txt-updater"}), timeout=10) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError(tr("Die GitHub-Antwort ist zu groß."))
    return content


def read_version(content):
    match = VERSION_LINE.search(content)
    if not match:
        raise ValueError(tr("Keine gültige Versionsnummer gefunden."))
    return match[1].decode("ascii")


def version_key(version):
    return tuple(map(int, version.split(".")))


def check(current):
    head = json.loads(fetch(f"https://api.github.com/repos/{REPOSITORY}/commits/main", 2_000_000))
    commit = head["sha"]
    if not COMMIT.fullmatch(commit):
        raise ValueError(tr("Ungültiger GitHub-Commit."))
    version = read_version(fetch(
        f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/speaker_names.py", 64_000))
    if version_key(version) > version_key(current):
        print(json.dumps({"commit": commit, "version": version}))


def extract_app(archive, root, prefix):
    """Unpack only app sources and approved resources into an empty staging directory."""
    allowed = {"install.sh", "start.sh", "uninstall.sh", "cli_i18n.sh", "requirements.txt",
               "README.md", "ANLEITUNG.md", "LICENSE", "THIRD_PARTY_NOTICES.md"}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r|gz") as package:
        total = 0
        for item in package:
            total += item.size
            if total > 16_000_000:
                raise ValueError(tr("Das entpackte Update ist zu groß."))
            path = PurePosixPath(item.name)
            if not item.isfile() or not path.parts or path.parts[0] != prefix:
                continue
            parts = path.parts[1:]
            if len(parts) == 1:
                include = (path.name in allowed or path.suffix in {".py", ".svg"}
                           or re.fullmatch(r"MANUAL\.[a-z]{2,3}(?:[-_][A-Za-z0-9]+)*\.md", path.name))
            elif len(parts) == 2 and parts[0] == "docs":
                include = path.name in {"hauptfenster.png", "main-window-en.png"}
            elif len(parts) == 3 and parts[0] == "locales":
                include = (re.fullmatch(r"[a-z]{2,3}(?:[-_][A-Za-z0-9]+)*", parts[1])
                           and (re.fullmatch(r"[A-Za-z0-9_-]+\.json", path.name)
                                or path.name == "installer.tsv"))
            else:
                include = False
            if include:
                target = root.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.extractfile(item) as source, target.open("xb") as stream:
                    stream.write(source.read())


def install(commit, expected_version):
    if not COMMIT.fullmatch(commit):
        raise ValueError(tr("Ungültiger GitHub-Commit."))
    print(tr("Lade meeting2txt {version} von GitHub …", version=expected_version), flush=True)
    archive = fetch(f"{REPO_URL}/archive/{commit}.tar.gz", 16_000_000)
    with tempfile.TemporaryDirectory(prefix="meeting2txt-update-") as directory:
        root = Path(directory)
        extract_app(archive, root, f"meeting2txt-{commit}")
        if read_version((root / "speaker_names.py").read_bytes()) != expected_version:
            raise ValueError(tr("Die Paketversion stimmt nicht mit der angekündigten Version überein."))
        subprocess.run(["bash", "install.sh"], cwd=root, check=True)


def install_and_restart(commit, expected_version):
    try:
        install(commit, expected_version)
    except Exception as error:
        print(tr("Update fehlgeschlagen: {error}", error=error), file=sys.stderr)
    else:
        launcher = Path.home() / ".local/bin/meeting2txt"
        try:
            subprocess.Popen([str(launcher)], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError as error:
            print(tr("Update fertig. Neustart fehlgeschlagen: {error}", error=error), file=sys.stderr)
            print(tr("Starte meeting2txt über {launcher}.", launcher=launcher), file=sys.stderr)
        else:
            return 0
    if sys.stdin.isatty():
        input(tr("Enter drücken, um das Fenster zu schließen …"))
    return 1


if __name__ == "__main__":
    if sys.argv[1] == "check":
        try:
            check(sys.argv[2])
        except (OSError, ValueError, KeyError, TypeError):
            sys.exit(1)
    elif sys.argv[1] == "install":
        sys.exit(install_and_restart(*sys.argv[2:]))
