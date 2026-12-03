"""Private, continuously flushed diagnostics for one desktop session."""
import faulthandler
import logging
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError

from i18n import tr


logger = logging.getLogger("meeting2txt")
logger.addHandler(logging.NullHandler())
logger.propagate = False
session_path = None


def component(name):
    return logger.getChild(name)


def diagnostic_fields(error):
    cause = error.__cause__ or error.__context__
    for item in (error, cause):
        code = item.code if isinstance(item, HTTPError) else getattr(getattr(item, "response", None), "status_code", None)
        if isinstance(code, int):
            return {"error_type": type(error).__name__, "http_status": code}
    return {"error_type": type(error).__name__, "http_status": None}


def start(version):
    global session_path
    if session_path is not None:
        return
    directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "meeting2txt"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        prefix = datetime.now().strftime("session-%Y%m%d-%H%M%S-")
        stream = NamedTemporaryFile(mode="a", encoding="utf-8", prefix=prefix, suffix=".log",
                                    dir=directory, delete=False)
    except OSError:
        print(tr("meeting2txt: Sitzungslog konnte nicht angelegt werden."), file=sys.stderr)
        return
    session_path = Path(stream.name)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)-7s [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    faulthandler.enable(file=stream)

    pointer = session_path.with_suffix(".link")
    try:
        pointer.symlink_to(session_path.name)
        pointer.replace(directory / "latest.log")
    except OSError:
        pointer.unlink(missing_ok=True)

    def report_exception(kind, value, trace):
        # Traceback messages and source lines may contain user data.
        logger.error(tr("Unbehandelte Ausnahme: %s"), kind.__name__)
        for frame in traceback.extract_tb(trace):
            logger.error("  %s:%d · %s", Path(frame.filename).name, frame.lineno, frame.name)
        sys.__excepthook__(kind, value, trace)

    sys.excepthook = report_exception
    logger.info(tr("Sitzung gestartet · Version=%s · PID=%d · Python=%s"),
                version, os.getpid(), sys.version.split()[0])
