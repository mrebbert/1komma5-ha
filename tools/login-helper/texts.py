"""User-facing texts, German and English, chosen by the system language.

German systems get German, every other system gets English. The menu labels
match the integration's translations in Home Assistant.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

_GERMAN_PRIMARY_ID = 0x07  # Windows LANGID, lower 10 bits

TEXTS: dict[str, dict[str, str]] = {
    "de": {
        "title": "1KOMMA5° Anmeldung für Home Assistant",
        "intro": "Gleich öffnet sich ein Browserfenster. Melde dich dort an.",
        "copied": "Fertig. Der Token liegt in deiner Zwischenablage.",
        "copy_manually": "Fertig. Kopiere diese Zeile:",
        "next_steps": (
            "Einen Schritt braucht es noch: Trage den Token in Home Assistant ein.\n"
            "\n"
            "1KOMMA5° ist dort schon eingerichtet:\n"
            "  1. Beim Eintrag auf die drei Punkte, dann 'Neu konfigurieren'.\n"
            "     (Fordert Home Assistant dich zur erneuten Anmeldung auf,\n"
            "     klicke stattdessen darauf.)\n"
            "  2. 'Mit Refresh-Token anmelden' wählen und den Token einfügen.\n"
            "  Geräte, Entitäten und Verlauf bleiben erhalten.\n"
            "\n"
            "Du richtest 1KOMMA5° zum ersten Mal ein:\n"
            "  1. 'Eintrag hinzufügen'.\n"
            "  2. 'Mit Refresh-Token anmelden' wählen und den Token einfügen."
        ),
        "open_question": "Home Assistant jetzt öffnen? [J/n] ",
        "press_enter": "Zum Schließen Enter drücken.",
        "login_failed": "Die Anmeldung hat nicht geklappt: {reason}",
        "unexpected": "Unerwarteter Fehler: {reason}",
        "install_browser": "Bitte installiere Google Chrome oder Microsoft Edge.",
        "browser_not_found": "Weder Google Chrome noch Microsoft Edge gefunden.",
        "browser_not_started": "Der Browser ließ sich nicht starten.",
        "browser_silent": "Der Browser antwortet nicht.",
        "window_closed": "Das Browserfenster wurde vor der Anmeldung geschlossen.",
        "timed_out": "Die Anmeldung hat zu lange gedauert.",
        "rejected": "Anmeldung abgelehnt: {reason}",
    },
    "en": {
        "title": "1KOMMA5° sign-in for Home Assistant",
        "intro": "A browser window opens now. Sign in there.",
        "copied": "Done. The token is on your clipboard.",
        "copy_manually": "Done. Copy this line:",
        "next_steps": (
            "One step is left: enter the token in Home Assistant.\n"
            "\n"
            "1KOMMA5° is already set up there:\n"
            "  1. Open the three-dot menu of the entry, then 'Reconfigure'.\n"
            "     (If Home Assistant asks you to re-authenticate,\n"
            "     click that instead.)\n"
            "  2. Choose 'Log in with refresh token' and paste the token.\n"
            "  Devices, entities and history stay as they are.\n"
            "\n"
            "You are setting up 1KOMMA5° for the first time:\n"
            "  1. 'Add entry'.\n"
            "  2. Choose 'Log in with refresh token' and paste the token."
        ),
        "open_question": "Open Home Assistant now? [Y/n] ",
        "press_enter": "Press Enter to close.",
        "login_failed": "The sign-in did not work: {reason}",
        "unexpected": "Unexpected error: {reason}",
        "install_browser": "Please install Google Chrome or Microsoft Edge.",
        "browser_not_found": "Neither Google Chrome nor Microsoft Edge was found.",
        "browser_not_started": "The browser could not be started.",
        "browser_silent": "The browser does not respond.",
        "window_closed": "The browser window was closed before you signed in.",
        "timed_out": "The sign-in took too long.",
        "rejected": "Sign-in rejected: {reason}",
    },
}

_language = "en"


def system_language() -> str:
    """Return ``de`` on a German system, otherwise ``en``."""
    if sys.platform == "win32":
        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return "de" if langid & 0x3FF == _GERMAN_PRIMARY_ID else "en"
    if sys.platform == "darwin":
        # The UI language; LANG in the terminal often differs from it.
        try:
            output = subprocess.run(
                ["defaults", "read", "-g", "AppleLanguages"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError):
            output = ""
        languages = [
            line.strip(' \t",') for line in output.splitlines() if line.strip(" ()")
        ]
        if languages:
            return "de" if languages[0].startswith("de") else "en"
    return "de" if os.environ.get("LANG", "").startswith("de") else "en"


def set_language(language: str) -> None:
    """Select the language for all following :func:`text` calls."""
    global _language
    _language = language if language in TEXTS else "en"


def text(key: str, **values: object) -> str:
    """Return the text for ``key`` in the selected language."""
    return TEXTS[_language][key].format(**values)
