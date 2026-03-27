# Claude Usage Menu Bar

A lightweight macOS menu bar app that shows your **claude.ai subscription usage** at a glance — no more navigating to Settings to check your percentage.

```
[Claude: 73%] ← lives in your menu bar
```

Click it to see:
```
Usage: 73%
Messages: 36 / 50
Resets in: 2h 30m
Updated: 2 min ago
──────────────────
Refresh Now
Open Claude Settings
──────────────────
Quit
```

---

## Requirements

- macOS
- Python 3.9+

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Get your session key

1. Open **Chrome** (or Safari/Firefox) and go to [claude.ai](https://claude.ai) — log in if needed.
2. Open **DevTools**: `F12` or `Cmd+Option+I`
3. Go to **Application** → **Storage** → **Cookies** → `https://claude.ai`
4. Find the cookie named **`sessionKey`** and copy its value (it starts with `sk-ant-sid-`)

### 3. Configure the app

```bash
cp config.example.json config.json
```

Open `config.json` and paste your session key:

```json
{
  "session_key": "sk-ant-sid-01-xxxxxxxxxxxxxxxx",
  "refresh_interval_minutes": 5
}
```

### 4. Run

```bash
python menu_bar.py
```

A `Claude: ...` icon will appear in your menu bar. It updates automatically every 5 minutes (configurable).

---

## Auto-start on login (optional)

To have the app launch automatically when you log in:

1. Open **System Settings** → **General** → **Login Items**
2. Click **+** and add a new item
3. Choose a shell script wrapper like:

```bash
#!/bin/bash
cd /path/to/pmm-ai-tests
/usr/bin/python3 menu_bar.py
```

Or use `launchd` for more control.

---

## Troubleshooting

### `Claude: Login ⚠` in the menu bar

Your session key has expired. Go back to your browser, copy a fresh `sessionKey` cookie value, and update `config.json`.

### `Claude: ⚠` — "Endpoint not found"

Claude.ai's internal API may have changed. To find the current usage endpoint:

1. Open **Chrome DevTools** on [claude.ai/settings](https://claude.ai/settings)
2. Go to the **Network** tab, filter by `Fetch/XHR`
3. Refresh the page and look for requests with "usage", "rate_limit", or "limit" in the URL
4. Copy the path and add it to `USAGE_ENDPOINT_PATTERNS` in `claude_usage.py`

### `Claude: ✗` — network error

Check your internet connection. The app will retry on the next refresh interval.

---

## How it works

The app calls the same internal REST API that [claude.ai/settings](https://claude.ai/settings) uses, authenticated with your browser session cookie. It sends browser-like headers to avoid being rejected as a bot.

Your session key is stored only in `config.json` on your local machine (which is `.gitignore`d).
