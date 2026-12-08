"""Portable per-recording processing choices and local-time schedule windows."""
import json
from datetime import datetime, time, timedelta

from i18n import tr
from transcripts import TranscriptFiles, _atomic_write, directory_lock

MODES = {"manual": "Manuell", "immediate": "Sofort", "scheduled": "Zeitplan"}
STATES = {"pending": "Für Zeitplan vorgesehen", "running": "Wird verarbeitet",
          "done": "Fertig", "cancelled": "Abgebrochen", "error": "Fehler"}
WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def plan_path(source):
    files = TranscriptFiles.for_recording(source)
    return files.prefix.with_name(files.prefix.name + ".plan.json")


def read_plan(source):
    try:
        value = json.loads(plan_path(source).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"mode": "manual", "state": "idle"}
    if (not isinstance(value, dict) or value.get("mode") not in MODES
            or value.get("state") not in {"idle", *STATES}):
        raise ValueError(tr("Ungültiger Verarbeitungsplan für diese Aufnahme."))
    return value


def update_plan(source, **changes):
    with directory_lock(source.folder):
        value = {**read_plan(source), **changes}
        if value["mode"] not in MODES or value["state"] not in {"idle", *STATES}:
            raise ValueError(tr("Ungültiger Verarbeitungsplan für diese Aufnahme."))
        path = plan_path(source)
        _atomic_write(path, (json.dumps(value, ensure_ascii=False) + "\n").encode(), overwrite=path.exists())
    return value


def choose_mode(source, mode):
    # Actual result files, rather than a saved plan flag, decide which work is still needed.
    value = read_plan(source)
    state = "done" if mode == "manual" and value["state"] == "done" else "idle" if mode == "manual" else "pending"
    return update_plan(source, mode=mode, state=state)


def plan_label(value):
    state, mode = value["state"], value["mode"]
    if state == "pending":
        return tr("Sofort vorgesehen") if mode == "immediate" else tr("Für Zeitplan vorgesehen")
    return tr(STATES[state]) if state in STATES else tr(MODES[mode])


def default_mode(settings):
    value = settings.value("plan/default", "manual", type=str)
    return value if value in MODES else "manual"


def schedule(settings):
    def clock(key, fallback):
        try:
            return time.fromisoformat(settings.value(key, fallback, type=str))
        except ValueError:
            return time.fromisoformat(fallback)
    start, end = clock("plan/start", "22:00"), clock("plan/end", "06:00")
    raw = settings.value("plan/days", "0,1,2,3,4,5,6", type=str)
    days = {int(day) for day in raw.split(",") if day in {str(n) for n in range(7)}}
    return start, end, days


def windows(settings, now=None):
    """Weekdays refer to the start of a window, including overnight windows."""
    now = now or datetime.now().astimezone()
    start, end, days = schedule(settings)
    if not settings.value("plan/enabled", True, type=bool) or not days or start == end:
        return
    for offset in range(-1, 8):
        day = now.date() + timedelta(days=offset)
        if day.weekday() in days:
            first = datetime.combine(day, start, tzinfo=now.tzinfo)
            last = datetime.combine(day + timedelta(days=end < start), end, tzinfo=now.tzinfo)
            yield first, last


def current_window(settings, now=None):
    now = now or datetime.now().astimezone()
    return next(((start, end) for start, end in windows(settings, now) if start <= now < end), None)


def next_window(settings, now=None):
    now = now or datetime.now().astimezone()
    return next(((start, end) for start, end in windows(settings, now) if start > now), None)


def due(value, settings, now=None):
    return (value["state"] in {"pending", "running"} and
            (value["mode"] == "immediate" or value["mode"] == "scheduled" and
             current_window(settings, now) is not None))
