---
title: Refresh-token login
description: Why the 1KOMMA5° integration needs a refresh token since December 2026, who is affected, and the full guide to set up, re-authenticate or migrate with the login program or onekommafive-login.
---

# Login with a refresh token

!!! warning "Action required after a Home Assistant restart"
    1KOMMA5° put a captcha on its login page in December 2026. A running setup keeps working until Home Assistant restarts. At the next start Home Assistant has to log in with the password again, the captcha blocks that, and the integration asks for reauthentication. **Migrate once with the steps below**, ideally before you restart.

## What happened

Since December 2026 the login page `auth.1komma5grad.com` shows a Cloudflare Turnstile captcha. A person solves it in a browser; a headless client such as Home Assistant cannot. Password login in the config flow therefore fails.

Only the login page is blocked. Once a login has succeeded, the vendor issues a long-lived **refresh token**. The token renews access in the background without any captcha. The integration now takes that token directly: you sign in once in a real browser, solve the captcha yourself, and hand the token to Home Assistant. Home Assistant keeps no password for such an entry.

This is not a captcha bypass. A person solves it as intended; Home Assistant only receives the token the vendor issues for that login.

## Who needs this

| Your situation | What to do |
|----------------|------------|
| New setup | Choose **Log in with refresh token** when you add the integration ([New setup](#new-setup)). |
| Running setup, Home Assistant not restarted yet | Reconfigure the entry now ([Existing setup](#existing-setup-reconfigure)). The restart then passes without a notice. |
| Home Assistant restarted and shows "Re-authentication required" | Re-authenticate with a token ([Token rejected or missing](#token-rejected-or-missing-reauthentication)). |
| Several 1KOMMA5° systems under one account | Repeat for each entry. One token covers the account, each entry stores it separately. |

Update the integration to v0.1.83 or newer first (HACS: **Redownload**) and restart once. The restart is the moment the notice appears; the steps below clear it.

## Step 1: get a token

You need a computer with a screen and Google Chrome or Microsoft Edge, because you solve the captcha in a browser window. It does not need to be the one running Home Assistant.

| Your computer | How to get the token |
|---------------|----------------------|
| Windows | [**Download for Windows**](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-windows.exe) |
| Mac with Apple Silicon (M1 or newer) | [**Download for Apple Silicon**](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-macos-apple-silicon.zip) |
| Mac with Intel processor | [**Download for Intel Macs**](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-macos-intel.zip) |
| Linux | No download; use the [command line](#command-line-linux-and-alternative) |

### Login program (Windows and macOS)

A single file, nothing to install. It speaks German on German systems and English everywhere else. It is attached to every release from v0.1.84.

1. Download the file for your computer: [Windows](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-windows.exe), [Mac with Apple Silicon](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-macos-apple-silicon.zip) or [Mac with Intel](https://github.com/mrebbert/1komma5-ha/releases/latest/download/1komma5-login-macos-intel.zip). On a Mac, double-click the ZIP to unpack it.
2. Double-click the program. It is not signed with a paid developer certificate, so your system blocks it the first time. You only have to allow it once, and only do this for a file you downloaded from the links on this page.

    **macOS**

    1. A dialog says that Apple could not verify `1komma5-login`. Click **Done**. Do **not** click **Move to Trash**.
    2. Open the Apple menu, then **System Settings → Privacy & Security**.
    3. Scroll down to **Security**. Next to the message that `1komma5-login` was blocked, click **Open Anyway**.
    4. Confirm with **Open Anyway** and your Mac password or Touch ID. A Terminal window opens with the program.

    **Windows**

    1. If your browser warns about the download, choose **Keep**.
    2. Double-click the file. In the blue "Windows protected your PC" dialog, click **More info**, then **Run anyway**.

3. A browser window opens on the 1KOMMA5° sign-in page. It is a fresh profile, separate from your own browser. Sign in and solve the captcha.
4. The browser window closes and the program puts the token on your clipboard.
5. Continue with [step 2](#step-2-enter-the-token-in-home-assistant). The program offers to open Home Assistant for you.

!!! note "Test status"
    The sign-in has been tried on a Mac with Apple Silicon. The Windows and Intel Mac builds pass an automated browser test, but a real sign-in has not been tried on them yet. If it fails there, use the command line below and [open an issue](https://github.com/mrebbert/1komma5-ha/issues).

### Command line (Linux and alternative)

With Python installed, this works on any system:

```
pipx run --spec "onekommafive[login]" onekommafive-login
```

With [uv](https://docs.astral.sh/uv/) installed, this does the same:

```
uvx --from "onekommafive[login]" onekommafive-login
```

1. A browser window opens on the 1KOMMA5° sign-in page. It is a fresh profile, separate from your own browser.
2. Sign in with your 1KOMMA5° email and password and solve the captcha.
3. The window closes and the command prints the refresh token on its own line.
4. Copy the token. Run the command in your own terminal and do not paste the token into chats or issues.
5. Continue with [step 2](#step-2-enter-the-token-in-home-assistant).

| Option | Meaning |
|--------|---------|
| `--browser chrome` (default), `msedge`, `chromium` | Browser to drive. `chrome` and `msedge` use the installed browser. `chromium` uses Playwright's own build; run `playwright install chromium` once first. |
| `--timeout SECONDS` | How long to wait for you to finish signing in. |
| `--verbose` | Troubleshooting output on stderr. |

!!! note "Python and browser"
    `pipx run` and `uvx` fetch the tool into a temporary environment, so nothing stays installed. If neither is available, install one of them first, or use a virtual environment with `pip install "onekommafive[login]"` and run `onekommafive-login`.

## Step 2: enter the token in Home Assistant

### New setup

1. **Settings, Devices & services, Add integration, 1KOMMA5°**.
2. Choose **Log in with refresh token (recommended)**.
3. Enter your email address and paste the token. Surrounding spaces and line breaks are removed.
4. If the account holds several systems, pick one as usual.

### Existing setup (reconfigure)

1. **Settings, Devices & services, 1KOMMA5°, three-dot menu, Reconfigure**.
2. Choose **Log in with refresh token** and continue as above. The stored password is removed.

Entities, history, areas and the Energy Dashboard configuration stay as they are; only the credential changes.

### Token rejected or missing (reauthentication)

Home Assistant shows a repair notice, "Re-authentication required". Open it, choose **Log in with refresh token** and paste a fresh token from step 1.

## What Home Assistant stores

| Where | What | Notes |
|-------|------|-------|
| Config entry, `.storage/core.config_entries` | Email address and the refresh token | An entry holds a password or a token, never both. |
| Token cache, `.storage/onekommafive.token.<entry_id>` | The current access token | Written with owner-only permissions. Deleted when you remove the integration. |

Both files are part of Home Assistant backups, so treat a backup like a credential store. The token is redacted in diagnostics downloads.

## How long the token lasts

- **Restarts:** the token survives restarts. At startup the integration exchanges it for a new access token; no login and no captcha are involved.
- **Refreshes:** access tokens last 24 hours and renew in the background. The vendor does not rotate the refresh token, so the stored token stays the same.
- **Expiry:** the vendor does not state a lifetime for the refresh token. If it stops working, Home Assistant shows the reauthentication notice and you run step 1 again. A password change or signing out everywhere may invalidate it.

## Security

The refresh token grants API access to your 1KOMMA5° account until the vendor revokes it. Treat it like a password: do not post it in logs, issues or chats, and do not commit it to a repository. If it leaked, remove the integration, sign out of 1KOMMA5° everywhere and set up again with a fresh token.

## Going back to the password

The menu keeps **Log in with password**. It works again once the vendor removes the captcha. Choosing it in reconfigure replaces the token with the password and deletes the token cache.

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| Notice "Re-authentication required" after a restart | The password login met the captcha. Follow [Token rejected or missing](#token-rejected-or-missing-reauthentication). |
| Log shows `Login blocked by Auth0 captcha` | The entry still uses a password. Reconfigure it with a token. |
| The form says "refresh token rejected" | The token has extra characters, is incomplete, or is no longer valid. Run step 1 again and paste the whole token. |
| `onekommafive-login` reports that Playwright is missing | Run the command exactly as shown, including `--spec "onekommafive[login]"` (`--from` with `uvx`). |
| No browser window opens | Install Google Chrome or Microsoft Edge. On the command line you can also pass `--browser msedge` or `--browser chromium`. |
| macOS login program v0.1.84 reports `CERTIFICATE_VERIFY_FAILED` | Download the latest version. With v0.1.84, start it in Terminal with `SSL_CERT_FILE=/etc/ssl/cert.pem ~/Downloads/1komma5-login` (adjust the path to where you unpacked it). |
| The login program does not start | Confirm the security prompt as described under [Login program](#login-program-windows-and-macos), or use the command line. |
| The captcha does not appear or cannot be solved in the opened window | Try `--browser chromium` after `playwright install chromium`, or another computer. If it persists, open an issue and attach the `--verbose` output without the token. |
| The command times out | Sign in within the time limit, or raise `--timeout`. |
| The notice returns days later | The token was invalidated, for example by a password change. Run step 1 again. |

## Background

The login program and the command run the same OAuth sign-in as the 1KOMMA5° mobile app, with the app's client ID. Each opens the browser on the authorize page, waits for the redirect that carries a one-time code, exchanges that code for tokens and hands you only the refresh token. Home Assistant then calls the token endpoint with that refresh token; that endpoint shows no captcha. The SDK behind this is [`onekommafive`](https://github.com/mrebbert/1komma5-api) from version 1.6.2.
