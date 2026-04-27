# Claude Usage Menu Bar

A macOS menu bar app that shows your **claude.ai subscription usage** at a glance.

```
C: 73% ← lives in your menu bar, no Dock icon
```

Click it to see:
```
Usage: 73%
Messages: 36 / 50        ← standard accounts
  — or —
Spend: $10.06 / $500.00  ← enterprise accounts
Resets in: 2h 30m
Updated: 2 min ago
──────────────────
Refresh Now
Open Claude Settings
Update Session Key
Show Debug Log
──────────────────
Quit
```

On first launch it asks for your session key — no config file editing required.

---

## Build & install (recommended)

### Requirements

- macOS
- Python 3.9+

### One command

```bash
./build_app.sh
```

This installs dependencies, builds `Claude Usage.app`, and offers to copy it to `/Applications`.

Once installed, launch it from **Spotlight** (`Cmd+Space` → type "Claude Usage") or double-click it in `/Applications` like any other app.

---

## First launch — session key setup

The first time you open the app, a dialog will appear asking for your `sessionKey`:

1. Open **Chrome** and go to [claude.ai](https://claude.ai) (log in if needed)
2. Press `Cmd+Option+I` to open DevTools
3. Click **Application** → **Storage** → **Cookies** → `https://claude.ai`
4. Find the cookie named **`sessionKey`** and copy its value (starts with `sk-ant-sid-`)
5. Paste it into the dialog and click **Save & Connect**

Your key is stored in `~/Library/Application Support/ClaudeUsage/config.json` — never in the app bundle, never committed to git.

To update the key later, click the menu bar item → **Update Session Key**.

---

## Auto-start on login (optional)

To have Claude Usage launch automatically:

1. Open **System Settings** → **General** → **Login Items**
2. Click **+** → navigate to `/Applications/Claude Usage.app` → click **Open**

---

## Run without building (development)

```bash
pip install -r requirements.txt
python menu_bar.py
```

---

## Configuration

The config file lives at `~/Library/Application Support/ClaudeUsage/config.json`:

```json
{
  "session_key": "sk-ant-sid-...",
  "refresh_interval_minutes": 5
}
```

A template is provided at `config.example.json`. The refresh interval defaults to 5 minutes and can be changed by editing the config file directly.

---

## Enterprise accounts

For enterprise (credit-based) accounts the detail line shows dollar spend instead of message counts:

```
Spend: $10.06 / $500.00
```

Credits are fetched from the `overage_spend_limit` or `extra_usage` endpoints automatically — no configuration needed.

---

## Troubleshooting

### `C: Login ⚠`
Your session key has expired. Click the menu item → **Update Session Key** and paste a fresh one.

### `C: ⚠` — Endpoint not found
Claude.ai's internal API may have changed. To find the current usage endpoint:

1. Open **DevTools** on [claude.ai/settings](https://claude.ai/settings) → **Network** tab → filter by **Fetch/XHR**
2. Reload the page and look for requests with "usage", "rate_limit", or "limit" in the URL
3. Add the path to `USAGE_ENDPOINT_PATTERNS` in `claude_usage.py` and rebuild

### `C: ✗` — Network error
Check your internet connection. The app retries automatically on the next refresh interval.

### Debugging
Click **Show Debug Log** in the menu to open `~/Library/Application Support/ClaudeUsage/debug.log`. This file records every API request and response, useful for diagnosing endpoint or parsing issues.

---

## How it works

The app calls the same internal REST API that [claude.ai/settings](https://claude.ai/settings) uses, authenticated with your browser session cookie. Requests include standard browser headers so they're treated the same as web page traffic.

On each refresh the app:
1. Fetches your organization list from `/api/organizations`
2. Tries several known usage endpoint patterns for each org (e.g. `/usage`, `/rate_limit_status`, `/limits`, `/overage_spend_limit`)
3. Parses whichever endpoint responds — handling five different API response shapes used across standard and enterprise account types
4. Displays the highest utilization found across all orgs

Usage is polled every 5 minutes by default (configurable in `~/Library/Application Support/ClaudeUsage/config.json`).
