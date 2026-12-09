---
title: Refresh-token login
description: How to set up, re-authenticate or reconfigure the 1KOMMA5° integration with a refresh token while the vendor's login page shows a captcha.
---

# Login with a refresh token

Since December 2026 the 1KOMMA5° login page `auth.1komma5grad.com` shows a Cloudflare Turnstile captcha. A person solves it in a browser, a headless client such as Home Assistant cannot. Password login in the config flow therefore fails for new setups.

**A running setup keeps working** until Home Assistant restarts: its token refreshes in the background without a captcha. At the next start Home Assistant has to log in again with the password, the captcha blocks that, and Home Assistant shows a "reauthentication required" notice. Use this page for a new setup, for that notice, or to move an existing entry off the password before you restart.

The approach: you sign in once in a real browser window, solve the captcha yourself, and copy a refresh token into Home Assistant. Home Assistant keeps no password and refreshes the token on its own from then on.

## Step 1: get a token

Run this on any computer that has Python and Chrome or Edge. The computer does not need to be the one running Home Assistant.

```
pipx run --spec "onekommafive[login]" onekommafive-login
```

With [uv](https://docs.astral.sh/uv/) installed, this does the same:

```
uvx --from "onekommafive[login]" onekommafive-login
```

1. A browser window opens on the 1KOMMA5° sign-in page.
2. Sign in with your 1KOMMA5° email and password and solve the captcha.
3. The window closes and the command prints the refresh token on its own line.

Options:

| Option | Meaning |
|--------|---------|
| `--browser chrome` (default), `msedge`, `chromium` | Browser to drive. `chromium` uses Playwright's own build; run `playwright install chromium` once first. |
| `--timeout SECONDS` | How long to wait for you to finish signing in. |
| `--verbose` | Troubleshooting output on stderr. |

## Step 2: enter the token in Home Assistant

### New setup

1. **Settings, Devices & services, Add integration, 1KOMMA5°**.
2. Choose **Log in with refresh token (recommended)**.
3. Enter your email address and paste the token.
4. If the account holds several systems, pick one as usual.

### Existing setup (reconfigure)

1. **Settings, Devices & services, 1KOMMA5°, three-dot menu, Reconfigure**.
2. Choose **Log in with refresh token** and continue as above. The stored password is removed.

### Token rejected (reauthentication)

Home Assistant shows a repair notice. Choose **Log in with refresh token** and paste a fresh token from step 1.

## What Home Assistant stores

- **Config entry** (`.storage/core.config_entries`): your email address and the refresh token.
- **Token cache** (`.storage/onekommafive.token.<entry_id>`): the current access token, written with owner-only permissions. Home Assistant deletes this file when you remove the integration.

Both files are part of Home Assistant backups. The token is removed from diagnostics downloads.

## Security

The refresh token grants API access to your 1KOMMA5° account until it is revoked. Treat it like a password: do not post it in logs, issues or chats, and do not commit it to a repository. If it leaked, remove the integration and sign out of 1KOMMA5° everywhere, then set up again with a fresh token.

## Limits

- **No captcha bypass.** You solve the captcha in the browser as intended. Home Assistant only receives the long-lived token the vendor issues for that login.
- **Token lifetime.** The vendor does not rotate the token on refresh, so one export is enough. A password reset or a sign-out everywhere may invalidate it; run step 1 again.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `onekommafive-login` reports that Playwright is missing | Run the command exactly as shown, including `--spec "onekommafive[login]"` (`--from` with `uvx`). |
| No browser window opens | Pass `--browser msedge` or `--browser chromium`, and check that a graphical session is available. |
| The command times out | Sign in within the time limit, or raise `--timeout`. |
| Home Assistant says "refresh token rejected" | The token was copied with extra characters or is no longer valid. Run step 1 again. |
