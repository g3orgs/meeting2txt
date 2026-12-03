"""Shared message catalogs for the desktop app and its command-line workers."""
import json
import logging
import os
import re
import sys
from pathlib import Path

LOCALES = Path(__file__).with_name("locales")
DEFAULT_LANGUAGE = "de"
ENV_LANGUAGE = "MEETING2TXT_LANGUAGE"


def _read_catalog(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and all(isinstance(value, str) for value in data.values()):
            return data
    except (OSError, ValueError):
        pass
    logging.getLogger("meeting2txt.i18n").warning("Invalid language file: %s", path)
    return {}


def available_languages():
    """Language codes are stable settings values. Display names are autonyms."""
    languages = {DEFAULT_LANGUAGE: "Deutsch"}
    for metadata in sorted(LOCALES.glob("*/language.json")):
        code = metadata.parent.name
        if not re.fullmatch(r"[a-z]{2,3}(?:[-_][A-Za-z0-9]+)*", code):
            continue
        name = _read_catalog(metadata).get("name")
        if isinstance(name, str) and name.strip():
            languages[code] = name
    return languages


def _messages(code):
    result = {}
    for path in sorted((LOCALES / code).glob("*.json")):
        if path.name != "language.json":
            result.update(_read_catalog(path))
    return result


_language = os.environ.get(ENV_LANGUAGE, DEFAULT_LANGUAGE)
if _language not in available_languages():
    _language = DEFAULT_LANGUAGE
_catalog = _messages(_language)
_qt_translator = None


def get_language():
    return _language


def set_language(code):
    """Apply a saved UI language, including Qt dialogs and future subprocesses."""
    global _language, _catalog, _qt_translator
    code = code if code in available_languages() else DEFAULT_LANGUAGE
    if code != _language:
        _catalog = _messages(code)
        _language = code
    os.environ[ENV_LANGUAGE] = code

    # CLI workers can load the same catalogs without depending on Qt.
    qt = sys.modules.get("PySide6.QtCore")
    if qt is None or (app := qt.QCoreApplication.instance()) is None:
        return
    locale = qt.QLocale(code)
    qt.QLocale.setDefault(locale)
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    translator = qt.QTranslator()
    directory = qt.QLibraryInfo.path(qt.QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(locale, "qtbase", "_", directory):
        app.installTranslator(translator)
        _qt_translator = translator


def format_number(value, precision):
    """Format a fixed-point value without changing the process-wide C locale."""
    return f"{value:.{precision}f}".replace(".", tr(","))


def tr(source, /, **values):
    """Translate a German source template, then interpolate application values."""
    template = _catalog.get(source, source)
    return template.format(**values) if values else template


class WorkerMessage(str):
    """A readable status with its source template for a GUI that may switch language."""

    def __new__(cls, source, /, **values):
        message = super().__new__(cls, tr(source, **values))
        arguments = {}
        for key, value in values.items():
            if isinstance(value, BaseException) and value.args and isinstance(value.args[0], WorkerMessage):
                value = value.args[0]
            if isinstance(value, WorkerMessage):
                arguments[key] = value.payload
            elif isinstance(value, (int, float)):
                arguments[key] = value
            else:
                # Filenames, model IDs and external error details are literal data.
                arguments[key] = str(value)
        message.payload = {"source": source, "values": arguments}
        return message


def render_message(message):
    """Render a worker's structured status using the current interface language."""
    values = {key: render_message(value) if isinstance(value, dict) else value
              for key, value in message["values"].items()}
    return tr(message["source"], **values)
