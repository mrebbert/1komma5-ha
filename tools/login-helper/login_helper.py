"""Double-click program that fetches a 1KOMMA5° refresh token.

Opens the installed browser for the sign-in, puts the token on the clipboard
and offers to open the integration page in Home Assistant. The token is
printed only when the clipboard is unavailable, and never written to disk.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import webbrowser

from cdp_login import NoBrowser, cdp_login
from onekommafive.errors import AuthenticationError
from selftest import run_selftest

HA_LINK = "https://my.home-assistant.io/redirect/integration?domain=onekommafive"


def copy_to_clipboard(text: str) -> bool:
    """Put ``text`` on the clipboard; return False if that is not possible."""
    command = ["pbcopy"] if sys.platform == "darwin" else ["clip"]
    try:
        subprocess.run(command, input=text.encode(), check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def run() -> int:
    """Guide the user through the sign-in and return the exit code."""
    print("1KOMMA5° Anmeldung für Home Assistant\n")
    print("Gleich öffnet sich ein Browserfenster. Melde dich dort an.\n")
    try:
        token = asyncio.run(cdp_login())
    except NoBrowser as err:
        print(f"\n{err}\nBitte installiere Google Chrome oder Microsoft Edge.")
        return 2
    except AuthenticationError as err:
        print(f"\nDie Anmeldung hat nicht geklappt: {err}")
        return 3

    if copy_to_clipboard(token):
        print("\nFertig. Der Token liegt in deiner Zwischenablage.")
    else:
        print(f"\nFertig. Kopiere diese Zeile:\n\n{token}\n")
    print(
        "\nEinen Schritt braucht es noch, in Home Assistant:\n"
        "  1. 1KOMMA5° öffnen, dann 'Neu konfigurieren' (oder 'Eintrag hinzufügen').\n"
        "  2. 'Mit Refresh-Token anmelden' wählen.\n"
        "  3. Token einfügen."
    )
    if input("\nHome Assistant jetzt öffnen? [J/n] ").strip().lower() != "n":
        webbrowser.open(HA_LINK)
    return 0


def main() -> None:
    """Entry point. The window stays open until the user presses Enter."""
    if "--selftest" in sys.argv:
        ok = asyncio.run(run_selftest())
        print("selftest ok" if ok else "selftest failed")
        sys.exit(0 if ok else 1)
    try:
        code = run()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as err:  # noqa: BLE001 - the window must stay readable
        print(f"\nUnerwarteter Fehler: {err}")
        code = 1
    input("\nZum Schließen Enter drücken.")
    sys.exit(code)


if __name__ == "__main__":
    main()
