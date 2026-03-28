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

TITLE_SETUP = "Claude: Setup"
TITLE_LOADING = "Claude: ..."
TITLE_AUTH_ERROR = "Claude: Login ⚠"
TITLE_ENDPOINT_ERROR = "Claude: ⚠"
TITLE_NETWORK_ERROR = "Claude: ✗"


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
        self._pending_timers: list = []  # keep timers alive until they fire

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
        # Show loading state immediately so the title leaves "Claude: Setup"
        self.title = TITLE_LOADING
        self._status_item.title = "Fetching usage…"
        self._fetch_in_background()

    # ── Fetch logic ──────────────────────────────────────────────────────────

    def _fetch_in_background(self):
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        try:
            data = self._client.get_usage()
            self._update_ui_success(data)
        except AuthError:
            # Session key rejected — prompt for a new one immediately
            self._schedule_ui(self._prompt_reauth)
        except UsageEndpointNotFound as exc:
            self._update_ui_error(TITLE_ENDPOINT_ERROR, str(exc))
        except NetworkError as exc:
            self._update_ui_error(TITLE_NETWORK_ERROR, f"Network error: {exc}")
        except Exception as exc:
            self._update_ui_error(TITLE_NETWORK_ERROR, f"Unexpected error: {exc}")

    def _prompt_reauth(self):
        self.title = TITLE_AUTH_ERROR
        self._status_item.title = "Session expired — enter a new key"
        if self._refresh_timer:
            self._refresh_timer.stop()
        cfg = self._run_setup_flow(first_run=False)
        if cfg:
            self._init_client(cfg)

    # rumps is not thread-safe; post UI updates via a short one-shot timer
    # so they run on the main thread. We keep a reference to each timer in
    # _pending_timers so Python doesn't garbage-collect it before it fires.
    def _schedule_ui(self, fn):
        def callback(timer):
            timer.stop()
            try:
                self._pending_timers.remove(timer)
            except ValueError:
                pass
            fn()
        t = rumps.Timer(callback, 0.05)
        self._pending_timers.append(t)
        t.start()

    def _update_ui_success(self, data: UsageData):
        now = datetime.now()

        def apply():
            with self._lock:
                self._last_updated = now

            self.title = f"Claude: {data.percentage}%"
            self._status_item.title = f"Usage: {data.percentage}%"

            if data.used is not None and data.limit is not None:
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

        self._schedule_ui(apply)

    def _update_ui_error(self, title: str, message: str):
        def apply():
            self.title = title
            self._status_item.title = message
            self._detail_item.hidden = True
            self._reset_item.hidden = True
            self._updated_item.hidden = True

        self._schedule_ui(apply)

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
        # Restart client with new key
        if self._refresh_timer:
            self._refresh_timer.stop()
        self._init_client(cfg)


def main():
    app = ClaudeUsageApp()
    app.run()


if __name__ == "__main__":
    main()
