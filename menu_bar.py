#!/usr/bin/env python3
"""
Claude Usage Menu Bar App

Shows your claude.ai subscription usage percentage in the macOS menu bar.
On first launch, prompts for your sessionKey cookie from claude.ai.

Run directly:   python menu_bar.py
Build as .app:  ./build_app.sh
"""

import json
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import rumps

from claude_usage import (
    AuthError,
    ClaudeUsageClient,
    NetworkError,
    UsageData,
    UsageEndpointNotFound,
)

# Config lives in the standard macOS location, not next to the script,
# so it survives app bundle moves and /Applications installs.
CONFIG_DIR = Path.home() / "Library" / "Application Support" / "ClaudeUsage"
CONFIG_PATH = CONFIG_DIR / "config.json"

TITLE_SETUP = "C: Setup"
TITLE_LOADING = "C: ..."
TITLE_AUTH_ERROR = "C: Login ⚠"
TITLE_ENDPOINT_ERROR = "C: ⚠"
TITLE_NETWORK_ERROR = "C: ✗"


def _read_config() -> Optional[dict]:
    if not CONFIG_PATH.exists():
        return None
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        key = cfg.get("session_key", "")
        if not key or key == "YOUR_SESSION_KEY_HERE":
            return None
        return cfg
    except (json.JSONDecodeError, OSError):
        return None


def _write_config(session_key: str, existing: Optional[dict] = None) -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = existing.copy() if existing else {"refresh_interval_minutes": 5}
    cfg["session_key"] = session_key
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)
    return cfg


def _prompt_session_key(title: str = "Claude Usage — Setup") -> Optional[str]:
    """Prompt for the session key using osascript.

    osascript dialogs always appear in front regardless of app activation
    policy, making them reliable for LSUIElement/menu-bar-only apps.
    Returns the entered key, or None if the user cancelled.
    """
    instructions = (
        "How to find your sessionKey:\\n\\n"
        "1. Open Chrome and go to claude.ai (log in)\\n"
        "2. Press Cmd+Option+I to open DevTools\\n"
        "3. Click Application > Cookies > https://claude.ai\\n"
        "4. Copy the value of the sessionKey cookie\\n"
        "   (starts with sk-ant-sid-)"
    )
    script = (
        f'display dialog "{instructions}" '
        f'with title "{title}" '
        f'default answer "" '
        f'buttons {{"Cancel", "Save & Connect"}} '
        f'default button "Save & Connect"'
    )
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        return None  # user clicked Cancel or closed the dialog
    # stdout is like: "button returned:Save & Connect, text returned:sk-ant-..."
    for part in result.stdout.strip().split(", "):
        if part.startswith("text returned:"):
            return part[len("text returned:"):].strip() or None
    return None


class ClaudeUsageApp(rumps.App):
    def __init__(self):
        super().__init__(TITLE_SETUP, quit_button=None)

        self._client: Optional[ClaudeUsageClient] = None
        self._config: Optional[dict] = None
        self._refresh_timer: Optional[rumps.Timer] = None
        self._last_updated: Optional[datetime] = None
        self._lock = threading.Lock()

        # Background threads write here; the poll timer reads on the main thread.
        # Value is ("success", UsageData) | ("error", title, message) | ("reauth", None)
        self._pending: Optional[tuple] = None

        # ── Menu items ──────────────────────────────────────────────────────
        self._status_item = rumps.MenuItem("Starting up…")
        self._status_item.set_callback(None)

        self._detail_item = rumps.MenuItem("")
        self._detail_item.set_callback(None)
        self._detail_item.hidden = True

        self._reset_item = rumps.MenuItem("")
        self._reset_item.set_callback(None)
        self._reset_item.hidden = True

        self._updated_item = rumps.MenuItem("")
        self._updated_item.set_callback(None)
        self._updated_item.hidden = True

        self.menu = [
            self._status_item,
            self._detail_item,
            self._reset_item,
            self._updated_item,
            None,
            rumps.MenuItem("Refresh Now", callback=self._on_refresh),
            rumps.MenuItem("Open Claude Settings", callback=self._open_settings),
            rumps.MenuItem("Update Session Key", callback=self._on_update_key),
            rumps.MenuItem("Show Debug Log", callback=self._open_log),
            None,
            rumps.MenuItem("Quit", callback=rumps.quit_application),
        ]

        # Poll for pending UI updates every 0.5 s on the main thread.
        self._poll_timer = rumps.Timer(self._poll_ui, 0.5)
        self._poll_timer.start()

        # Defer setup check so the app event loop is running before we show dialogs.
        t = rumps.Timer(self._on_startup, 0.1)
        t.start()

    # ── Startup / config ─────────────────────────────────────────────────────

    def _on_startup(self, timer):
        timer.stop()
        cfg = _read_config()
        if cfg is None:
            cfg = self._run_setup_flow(first_run=True)
            if cfg is None:
                rumps.quit_application()
                return
        self._init_client(cfg)

    def _run_setup_flow(self, first_run: bool = False) -> Optional[dict]:
        title = "Claude Usage — Setup" if first_run else "Claude Usage — Update Session Key"
        while True:
            key = _prompt_session_key(title=title)
            if key is None:
                return None  # user cancelled

            if not key.startswith("sk-ant-"):
                subprocess.run([
                    "osascript", "-e",
                    'display alert "Invalid Key" message '
                    '"That doesn\'t look like a Claude session key.\\n'
                    'It should start with \'sk-ant-sid-\'.\\n\\nPlease try again."',
                ])
                continue

            existing = _read_config()
            return _write_config(key, existing)

    def _init_client(self, cfg: dict):
        self._config = cfg
        self._client = ClaudeUsageClient(cfg["session_key"])
        interval = cfg.get("refresh_interval_minutes", 5) * 60
        self._refresh_timer = rumps.Timer(self._on_timer_refresh, interval)
        self._refresh_timer.start()
        self.title = TITLE_LOADING
        self._status_item.title = "Fetching usage…"
        self._fetch_in_background()

    # ── Fetch logic ──────────────────────────────────────────────────────────

    def _fetch_in_background(self):
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        try:
            data = self._client.get_usage()
            with self._lock:
                self._pending = ("success", data)
        except AuthError:
            with self._lock:
                self._pending = ("reauth", None)
        except UsageEndpointNotFound as exc:
            with self._lock:
                self._pending = ("error", TITLE_ENDPOINT_ERROR, str(exc))
        except NetworkError as exc:
            with self._lock:
                self._pending = ("error", TITLE_NETWORK_ERROR, f"Network error: {exc}")
        except Exception as exc:
            with self._lock:
                self._pending = ("error", TITLE_NETWORK_ERROR, f"Unexpected error: {exc}")

    def _poll_ui(self, _sender):
        """Called every 0.5 s on the main thread. Applies any pending update."""
        with self._lock:
            pending = self._pending
            self._pending = None
        if pending is None:
            return
        kind = pending[0]
        if kind == "success":
            self._apply_success(pending[1])
        elif kind == "error":
            self._apply_error(pending[1], pending[2])
        elif kind == "reauth":
            self._prompt_reauth()

    def _apply_success(self, data: UsageData):
        self._last_updated = datetime.now()
        self.title = f"C: {data.percentage}%"
        self._status_item.title = f"Usage: {data.percentage}%"

        if data.used is not None and data.limit is not None:
            # Enterprise stores credits in cents (from overage_spend_limit or extra_usage).
            is_credits = data.raw.get("currency") or data.raw.get("extra_usage")
            if is_credits:
                spent = f"${data.used / 100:.2f}"
                total = f"${data.limit / 100:.2f}"
                self._detail_item.title = f"Spend: {spent} / {total}"
            else:
                self._detail_item.title = f"Messages: {data.used} / {data.limit}"
            self._detail_item.hidden = False
        else:
            self._detail_item.hidden = True

        resets_in = data.resets_in_human()
        if resets_in:
            self._reset_item.title = f"Resets in: {resets_in}"
            self._reset_item.hidden = False
        else:
            self._reset_item.hidden = True

        self._updated_item.title = "Updated: just now"
        self._updated_item.hidden = False

    def _apply_error(self, title: str, message: str):
        self.title = title
        self._status_item.title = message
        self._detail_item.hidden = True
        self._reset_item.hidden = True
        self._updated_item.hidden = True

    def _prompt_reauth(self):
        self.title = TITLE_AUTH_ERROR
        self._status_item.title = "Session expired — enter a new key"
        if self._refresh_timer:
            self._refresh_timer.stop()
        cfg = self._run_setup_flow(first_run=False)
        if cfg:
            self._init_client(cfg)

    # ── Menu callbacks ───────────────────────────────────────────────────────

    def _on_refresh(self, _sender):
        if self._client is None:
            return
        self.title = TITLE_LOADING
        self._fetch_in_background()

    def _on_timer_refresh(self, _sender):
        if self._client is None:
            return
        self._fetch_in_background()
        with self._lock:
            if self._last_updated:
                elapsed = int((datetime.now() - self._last_updated).total_seconds() // 60)
                label = f"Updated: {elapsed} min ago" if elapsed > 0 else "Updated: just now"
                self._updated_item.title = label

    def _open_settings(self, _sender):
        subprocess.run(["open", "https://claude.ai/settings"], check=False)

    def _open_log(self, _sender):
        log_path = CONFIG_DIR / "debug.log"
        if log_path.exists():
            subprocess.run(["open", str(log_path)], check=False)
        else:
            subprocess.run([
                "osascript", "-e",
                'display alert "No log yet" message "No debug.log found — try refreshing first."'
            ])

    def _on_update_key(self, _sender):
        cfg = self._run_setup_flow(first_run=False)
        if cfg is None:
            return  # user cancelled — keep existing key
        if self._refresh_timer:
            self._refresh_timer.stop()
        self._init_client(cfg)


def main():
    app = ClaudeUsageApp()
    app.run()


if __name__ == "__main__":
    main()
