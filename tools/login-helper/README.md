# Login helper

A double-click program for users who do not want to install Python. It opens
the installed Chrome or Edge, lets the user sign in to 1KOMMA5° (including the
captcha), copies the refresh token to the clipboard and links to the
integration page in Home Assistant.

Linux is not supported; Linux users run `onekommafive-login`.

The program speaks German on German systems and English everywhere else.

## Build

Requires Python 3.13 or newer. PyInstaller builds for the platform it runs on.

```bash
cd tools/login-helper
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pyinstaller --onefile --console --name 1komma5-login \
  --exclude-module playwright login_helper.py
./dist/1komma5-login --selftest
```

`--selftest` starts the installed browser headless against a local server and
checks that the redirect is captured. It needs no account.

## Files

| File | Content |
|------|---------|
| `login_helper.py` | Flow, clipboard, Home Assistant link |
| `texts.py` | German and English texts, language detection |
| `cdp_login.py` | Browser sign-in over the Chrome DevTools Protocol |
| `selftest.py` | Redirect capture against a local server |

Tests: `tests/test_login_helper.py`.

## When the SDK changes

`cdp_login.py` uses private functions of `onekommafive`, so
`requirements.txt` pins an exact version. Raise the pin deliberately, then run
the tests and one real sign-in.
