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


REPOSITORY = "g3orgs/meeting2txt"
REPO_URL = f"https://github.com/{REPOSITORY}"
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION_LINE = re.compile(rb'^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$', re.MULTILINE)


def fetch(url, limit):
    with urlopen(Request(url, headers={"User-Agent": "meeting2txt-updater"}), timeout=10) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Die GitHub-Antwort ist zu groß.")
    return content


def read_version(content):
    match = VERSION_LINE.search(content)
    if not match:
        raise ValueError("Keine gültige Versionsnummer gefunden.")
    return match[1].decode("ascii")


def version_key(version):
    return tuple(map(int, version.split(".")))


def check(current):
    head = json.loads(fetch(f"https://api.github.com/repos/{REPOSITORY}/commits/main", 2_000_000))
    commit = head["sha"]
    if not COMMIT.fullmatch(commit):
        raise ValueError("Ungültiger GitHub-Commit.")
    version = read_version(fetch(
        f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/speaker_names.py", 64_000))
    if version_key(version) > version_key(current):
        print(json.dumps({"commit": commit, "version": version}))


def install(commit, expected_version):
    if not COMMIT.fullmatch(commit):
        raise ValueError("Ungültiger GitHub-Commit.")
    print(f"Lade meeting2txt {expected_version} von GitHub …", flush=True)
    archive = fetch(f"{REPO_URL}/archive/{commit}.tar.gz", 16_000_000)
    with tempfile.TemporaryDirectory(prefix="meeting2txt-update-") as directory, \
            tarfile.open(fileobj=io.BytesIO(archive), mode="r|gz") as package:
        root = Path(directory)
        allowed = {"install.sh", "start.sh", "uninstall.sh", "requirements.txt", "ANLEITUNG.md",
                   "LICENSE", "THIRD_PARTY_NOTICES.md"}
        total = 0
        for item in package:
            total += item.size
            if total > 16_000_000:
                raise ValueError("Das entpackte Update ist zu groß.")
            path = PurePosixPath(item.name)
            if (item.isfile() and len(path.parts) == 2 and path.parts[0] == f"meeting2txt-{commit}"
                    and (path.name in allowed or path.suffix in {".py", ".svg"})):
                with package.extractfile(item) as source, (root / path.name).open("xb") as target:
                    target.write(source.read())
        if read_version((root / "speaker_names.py").read_bytes()) != expected_version:
            raise ValueError("Die Paketversion stimmt nicht mit der angekündigten Version überein.")
        subprocess.run(["bash", "install.sh"], cwd=root, check=True)


def install_and_restart(commit, expected_version):
    try:
        install(commit, expected_version)
    except Exception as error:
        print(f"Update fehlgeschlagen: {error}", file=sys.stderr)
    else:
        launcher = Path.home() / ".local/bin/meeting2txt"
        try:
            subprocess.Popen([str(launcher)], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError as error:
            print(f"Update fertig. Neustart fehlgeschlagen: {error}", file=sys.stderr)
            print(f"Starte meeting2txt über {launcher}.", file=sys.stderr)
        else:
            return 0
    if sys.stdin.isatty():
        input("Enter drücken, um das Fenster zu schließen …")
    return 1


if __name__ == "__main__":
    if sys.argv[1] == "check":
        try:
            check(sys.argv[2])
        except (OSError, ValueError, KeyError, TypeError):
            sys.exit(1)
    elif sys.argv[1] == "install":
        sys.exit(install_and_restart(*sys.argv[2:]))
