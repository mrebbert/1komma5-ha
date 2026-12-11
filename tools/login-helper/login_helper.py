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

if __name__ == "__main__":
    # The frozen program carries the build machine's certificate path, which
    # users do not have, so verify against the operating system's trust store.
    # This has to run before aiohttp is imported: it builds its SSL context then.
    import truststore

    truststore.inject_into_ssl()

from cdp_login import NoBrowser, cdp_login  # noqa: E402
from onekommafive.errors import AuthenticationError  # noqa: E402
from selftest import run_selftest  # noqa: E402
from texts import set_language, system_language, text  # noqa: E402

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
    print(f"{text('title')}\n")
    print(f"{text('intro')}\n")
    try:
        token = asyncio.run(cdp_login())
    except NoBrowser as err:
        print(f"\n{err}\n{text('install_browser')}")
        return 2
    except AuthenticationError as err:
        print(f"\n{text('login_failed', reason=err)}")
        return 3

    if copy_to_clipboard(token):
        print(f"\n{text('copied')}")
    else:
        print(f"\n{text('copy_manually')}\n\n{token}")
    print(f"\n{text('next_steps')}")
    if input(f"\n{text('open_question')}").strip().lower() != "n":
        webbrowser.open(HA_LINK)
    return 0


def main() -> None:
    """Entry point. The window stays open until the user presses Enter."""
    set_language(system_language())
    if "--selftest" in sys.argv:
        ok = asyncio.run(run_selftest())
        print("selftest ok" if ok else "selftest failed")
        sys.exit(0 if ok else 1)
    try:
        code = run()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as err:  # noqa: BLE001 - the window must stay readable
        print(f"\n{text('unexpected', reason=err)}")
        code = 1
    input(f"\n{text('press_enter')}")
    sys.exit(code)


if __name__ == "__main__":
    main()
