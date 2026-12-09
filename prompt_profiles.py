"""Per-user prompt profiles with localized defaults and literal user edits."""
import json
import uuid

from i18n import tr

PROFILES_KEY = "text/profiles"
SELECTED_PROFILE_KEY = "text/selected_profile"
REDACTION = "Private Stellen bereinigen"
DEFAULT_TEMPLATES = {
    "Kurzes Meetingprotokoll": "Erstelle ein kurzes deutsches Meetingprotokoll mit Themen, Beschlüssen, Aufgaben und offenen Punkten.",
    "Aufgaben und Beschlüsse": "Liste Aufgaben und Beschlüsse auf. Nenne Verantwortliche und Fristen nur, wenn sie im Transkript ausdrücklich genannt werden.",
    "Eigener Prompt": "",
}


def default_profiles():
    # None means use the current language's built-in value, independently for
    # name and prompt. User strings are never passed through the translator.
    return [{"id": key, "name": None, "prompt": None} for key in DEFAULT_TEMPLATES]


def profile_name(profile):
    return tr(profile["id"]) if profile["name"] is None else profile["name"]


def profile_prompt(profile):
    return tr(DEFAULT_TEMPLATES[profile["id"]]) if profile["prompt"] is None else profile["prompt"]


def edited_profile(profile, name, prompt):
    key = profile["id"]
    name = name.strip()
    return {"id": key,
            "name": None if key in DEFAULT_TEMPLATES and name == tr(key) else name,
            "prompt": None if key in DEFAULT_TEMPLATES and prompt == tr(DEFAULT_TEMPLATES[key]) else prompt}


def new_profile(name, prompt=""):
    return {"id": "profile-" + uuid.uuid4().hex, "name": name.strip(), "prompt": prompt}


def _validate(profiles):
    if not isinstance(profiles, list):
        raise ValueError(tr("Ungültige Profilliste."))
    seen = set()
    for profile in profiles:
        if not isinstance(profile, dict) or set(profile) != {"id", "name", "prompt"}:
            raise ValueError(tr("Ungültiges Nacharbeitsprofil."))
        key, name, prompt = profile["id"], profile["name"], profile["prompt"]
        if not isinstance(key, str) or not key or key == REDACTION or key in seen:
            raise ValueError(tr("Ungültige oder doppelte Profilkennung."))
        seen.add(key)
        if not (name is None and key in DEFAULT_TEMPLATES) and (
                not isinstance(name, str) or not name.strip() or len(name) > 120):
            raise ValueError(tr("Bitte einen Profilnamen mit höchstens 120 Zeichen eingeben."))
        if not (prompt is None and key in DEFAULT_TEMPLATES) and not isinstance(prompt, str):
            raise ValueError(tr("Ungültiger Arbeitsauftrag im Profil."))


def load_profiles(settings):
    settings.sync()
    raw = settings.value(PROFILES_KEY, None)
    if raw is None:
        return default_profiles()
    try:
        document = json.loads(raw)
        if (not isinstance(document, dict) or document.get("format") != "meeting2txt-prompt-profiles"
                or document.get("version") != 1):
            raise ValueError
        profiles = document["profiles"]
        _validate(profiles)
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(tr("Die gespeicherten Nacharbeitsprofile sind beschädigt oder haben ein unbekanntes Format.")) from error
    return profiles


def save_profiles(settings, profiles, *, expected=None):
    _validate(profiles)
    settings.sync()
    if expected is not None and load_profiles(settings) != expected:
        raise ValueError(tr("Die Profile wurden inzwischen geändert. Bitte die Profilverwaltung erneut öffnen."))
    previous = settings.value(PROFILES_KEY, None)
    document = {"format": "meeting2txt-prompt-profiles", "version": 1, "profiles": profiles}
    settings.setValue(PROFILES_KEY, json.dumps(document, ensure_ascii=False))
    settings.sync()
    status = settings.status()
    if getattr(status, "value", status) != 0:
        if previous is None:
            settings.remove(PROFILES_KEY)
        else:
            settings.setValue(PROFILES_KEY, previous)
        settings.sync()
        raise OSError(tr("Die Profile konnten nicht gespeichert werden. Bitte die Schreibrechte der Einstellungen prüfen."))
