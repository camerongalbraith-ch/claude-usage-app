#!/usr/bin/env python3
"""
Claude Usage Menu Bar App

Shows your claude.ai subscription usage percentage in the macOS menu bar.

Usage:
    python menu_bar.py

Requirements:
    pip install rumps requests

Configuration:
    Copy config.example.json → config.json and fill in your sessionKey.
    See README.md for how to get your sessionKey from your browser.
"""

import json
import subprocess
import threading
from datetime import datetime
from pathlib import Path

import rumps

from claude_usage import (
    AuthError,
    ClaudeUsageClient,
    NetworkError,
    UsageData,
    UsageEndpointNotFound,
)

CONFIG_PATH = Path(__file__).parent / "config.json"
EXAMPLE_CONFIG_PATH = Path(__file__).parent / "config.example.json"

TITLE_LOADING = "Claude: ..."
TITLE_AUTH_ERROR = "Claude: Login ⚠"
TITLE_ENDPOINT_ERROR = "Claude: ⚠"
TITLE_NETWORK_ERROR = "Claude: ✗"


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"config.json not found. Copy config.example.json → config.json "
            f"and add your sessionKey."
        )
    with open(CONFIG_PATH) as f:
        cfg = json.load(f)
    if not cfg.get("session_key") or cfg["session_key"] == "YOUR_SESSION_KEY_HERE":
        raise ValueError(
            "session_key is not set in config.json. "
            "See README.md for how to get your sessionKey."
        )
    return cfg


class ClaudeUsageApp(rumps.App):
    def __init__(self, config: dict):
        super().__init__(TITLE_LOADING, quit_button=None)

        self.client = ClaudeUsageClient(config["session_key"])
        self.refresh_interval = config.get("refresh_interval_minutes", 5) * 60
        self._last_updated: datetime | None = None
        self._lock = threading.Lock()

        # ── Menu items ──────────────────────────────────────────────────────
        self._status_item = rumps.MenuItem("Fetching usage…")
        self._status_item.set_callback(None)  # non-clickable

        self._detail_item = rumps.MenuItem("")
        self._detail_item.set_callback(None)

        self._reset_item = rumps.MenuItem("")
        self._reset_item.set_callback(None)

        self._updated_item = rumps.MenuItem("")
        self._updated_item.set_callback(None)

        self.menu = [
            self._status_item,
            self._detail_item,
            self._reset_item,
            self._updated_item,
            None,
            rumps.MenuItem("Refresh Now", callback=self._on_refresh),
            rumps.MenuItem("Open Claude Settings", callback=self._open_settings),
            None,
            rumps.MenuItem("Quit", callback=rumps.quit_application),
        ]

        # ── Timers ──────────────────────────────────────────────────────────
        # Auto-refresh timer
        self._refresh_timer = rumps.Timer(self._on_timer_refresh, self.refresh_interval)
        self._refresh_timer.start()

        # Initial fetch (non-blocking)
        self._fetch_in_background()

    # ── Fetch logic ─────────────────────────────────────────────────────────

    def _fetch_in_background(self):
        t = threading.Thread(target=self._fetch, daemon=True)
        t.start()

    def _fetch(self):
        try:
            data = self.client.get_usage()
            self._update_ui_success(data)
        except AuthError as exc:
            self._update_ui_error(TITLE_AUTH_ERROR, str(exc))
        except UsageEndpointNotFound as exc:
            self._update_ui_error(TITLE_ENDPOINT_ERROR, str(exc))
        except NetworkError as exc:
            self._update_ui_error(TITLE_NETWORK_ERROR, f"Network error: {exc}")
        except Exception as exc:
            self._update_ui_error(TITLE_NETWORK_ERROR, f"Unexpected error: {exc}")

    # rumps requires UI updates to happen on the main thread; the idiomatic
    # pattern is a zero-delay Timer that fires once.
    def _schedule_ui(self, fn):
        t = rumps.Timer(lambda _: fn(), 0)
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

            self._updated_item.title = f"Updated: just now"

        self._schedule_ui(apply)

    def _update_ui_error(self, title: str, message: str):
        def apply():
            self.title = title
            self._status_item.title = message
            self._detail_item.hidden = True
            self._reset_item.hidden = True
            self._updated_item.hidden = True

        self._schedule_ui(apply)

    # ── Callbacks ────────────────────────────────────────────────────────────

    def _on_refresh(self, _sender):
        self.title = TITLE_LOADING
        self._fetch_in_background()

    def _on_timer_refresh(self, _sender):
        self._fetch_in_background()
        # Update the "last updated" label every minute if we have data
        with self._lock:
            if self._last_updated:
                elapsed = int((datetime.now() - self._last_updated).total_seconds() // 60)
                label = f"Updated: {elapsed} min ago" if elapsed > 0 else "Updated: just now"
                self._updated_item.title = label

    def _open_settings(self, _sender):
        subprocess.run(["open", "https://claude.ai/settings"], check=False)


def main():
    try:
        config = load_config()
    except (FileNotFoundError, ValueError) as exc:
        # Show a macOS alert then quit if config is missing/invalid
        rumps.alert(
            title="Claude Usage — Setup Required",
            message=str(exc),
            ok="OK",
        )
        return

    app = ClaudeUsageApp(config)
    app.run()


if __name__ == "__main__":
    main()
