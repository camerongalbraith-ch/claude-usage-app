"""
Claude.ai usage client.

Fetches subscription usage data from claude.ai's internal API using a session
cookie extracted from your browser.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests


CLAUDE_BASE = "https://claude.ai"

# Log to ~/Library/Application Support/ClaudeUsage/debug.log
_log_path = Path.home() / "Library" / "Application Support" / "ClaudeUsage" / "debug.log"
_log_path.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(_log_path),
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(__name__)

# Headers that make requests look like they come from a browser on the
# claude.ai settings page.
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://claude.ai/settings",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}

# Ordered list of endpoint patterns to try. {uuid} is replaced with the org UUID.
USAGE_ENDPOINT_PATTERNS = [
    "/api/organizations/{uuid}/usage",
    "/api/organizations/{uuid}/rate_limit_status",
    "/api/organizations/{uuid}/limits",
    "/api/usage_status",
    "/api/rate_limit_status",
]


class AuthError(Exception):
    """Session cookie is invalid or expired."""


class UsageEndpointNotFound(Exception):
    """None of the known usage endpoints returned usable data."""


class NetworkError(Exception):
    """Network or HTTP error unrelated to auth."""


@dataclass
class UsageData:
    percentage: int          # 0–100
    used: Optional[int]      # messages / tokens used (if returned by API)
    limit: Optional[int]     # total limit (if returned by API)
    resets_at: Optional[str] # ISO 8601 timestamp or human-readable string
    raw: dict                # full API response for debugging

    def resets_in_human(self) -> Optional[str]:
        """Return a human-readable 'X h Y m' string for time until reset."""
        if not self.resets_at:
            return None
        try:
            reset_dt = datetime.fromisoformat(self.resets_at.replace("Z", "+00:00"))
            delta = reset_dt - datetime.now(timezone.utc)
            total_seconds = int(delta.total_seconds())
            if total_seconds <= 0:
                return "soon"
            hours, remainder = divmod(total_seconds, 3600)
            minutes = remainder // 60
            if hours > 0:
                return f"{hours}h {minutes}m"
            return f"{minutes}m"
        except (ValueError, TypeError):
            return self.resets_at


class ClaudeUsageClient:
    def __init__(self, session_key: str):
        self.session_key = session_key
        self._http = requests.Session()
        self._http.headers.update(BROWSER_HEADERS)
        self._http.cookies.set("sessionKey", session_key, domain="claude.ai")

    def _get(self, path: str) -> requests.Response:
        url = CLAUDE_BASE + path
        try:
            resp = self._http.get(url, timeout=(5, 8))
        except requests.RequestException as exc:
            log.error("GET %s failed: %s", path, exc)
            raise NetworkError(str(exc)) from exc

        log.debug("GET %s -> %s", path, resp.status_code)
        if resp.status_code in (401, 403):
            log.warning("Auth rejected on %s: %s", path, resp.text[:200])
            raise AuthError(
                f"Session cookie rejected by claude.ai ({resp.status_code}). "
                "Please update your sessionKey in config.json."
            )
        return resp

    def _get_org_uuids(self) -> list:
        resp = self._get("/api/organizations")
        if resp.status_code != 200:
            log.error("/api/organizations returned %s: %s", resp.status_code, resp.text[:200])
            raise NetworkError(f"GET /api/organizations returned {resp.status_code}")
        orgs = resp.json()
        log.debug("/api/organizations response: %s", json.dumps(orgs)[:500])
        if not orgs:
            raise NetworkError("No organizations found in /api/organizations response")
        uuids = [o["uuid"] for o in orgs if o.get("uuid")]
        log.debug("org uuids: %s", uuids)
        return uuids

    def _get_account_uuid(self) -> Optional[str]:
        """Return the current user's account UUID, needed for enterprise endpoints."""
        resp = self._get("/api/account")
        if resp.status_code == 200:
            data = resp.json()
            log.debug("/api/account response: %s", json.dumps(data)[:300])
            return data.get("uuid") or data.get("account_uuid")
        log.debug("/api/account -> %s (not available)", resp.status_code)
        return None

    def get_usage(self) -> UsageData:
        """
        Fetch usage data from claude.ai.

        Tries each org's usage endpoints in turn, returning the result with the
        highest utilization (so the active/most-used org wins over an empty one).
        Also tries the enterprise overage_spend_limit endpoint.
        Raises UsageEndpointNotFound if no org returns usable data.
        """
        uuids = self._get_org_uuids()
        account_uuid = self._get_account_uuid()

        best: UsageData | None = None
        for uuid in uuids:
            endpoints = list(USAGE_ENDPOINT_PATTERNS)
            # Enterprise: credit-based spend limit endpoint
            if account_uuid:
                endpoints.insert(0, f"/api/organizations/{{uuid}}/overage_spend_limit?account_uuid={account_uuid}")
            else:
                endpoints.insert(0, "/api/organizations/{uuid}/overage_spend_limit")

            for pattern in endpoints:
                path = pattern.replace("{uuid}", uuid)
                resp = self._get(path)
                if resp.status_code in (404, 400, 422):
                    continue
                if resp.status_code == 200:
                    log.debug("%s response: %s", path, resp.text[:500])
                    try:
                        data = resp.json()
                        result = _parse_usage(data)
                        if best is None or result.percentage > best.percentage:
                            best = result
                        break  # found a working endpoint for this org; move to next org
                    except (ValueError, KeyError) as exc:
                        log.warning("%s parse failed: %s", path, exc)
                        continue
                else:
                    log.error("%s returned %s: %s", path, resp.status_code, resp.text[:200])
                    raise NetworkError(
                        f"Usage endpoint returned HTTP {resp.status_code}. "
                        "Try 'Update Session Key' if this persists."
                    )

        if best is not None:
            return best

        raise UsageEndpointNotFound(
            "None of the known usage endpoints returned usable data. "
            "See README for how to find the correct endpoint using browser DevTools."
        )


def _parse_usage(data: dict) -> UsageData:
    """
    Parse a usage API response into a UsageData object.

    Shape E — Enterprise /api/organizations/{uuid}/overage_spend_limit:
      {"used_credits": 1006, "monthly_credit_limit": 50000,
       "currency": "USD", "seat_tier": "enterprise_usage_based", ...}
      Credits are in cents (50000 = $500.00).

    Shape D — claude.ai /api/organizations/{uuid}/usage:
      {"five_hour": {"utilization": 31.0, "resets_at": "..."}, ...}
      Enterprise variant: five_hour/seven_day are null, data is in extra_usage:
      {"five_hour": null, "seven_day": null, ...,
       "extra_usage": {"is_enabled": true, "monthly_limit": 50000,
                       "used_credits": 1223.0, "utilization": 2.446}}

    Shape A — percentage + message counts:
      {"usage_percentage": 0.73, "messages_used": 36, "messages_limit": 50, ...}

    Shape B — nested message_limit object:
      {"message_limit": {"total": 50, "remaining": 14, ...}}

    Shape C — flat remaining/total:
      {"remaining": 14, "limit": 50, "reset_at": "..."}
    """
    if not isinstance(data, dict):
        raise ValueError(f"Expected dict response, got: {type(data).__name__}")

    percentage = None
    used = None
    limit = None
    resets_at = None

    # Shape E — Enterprise credit-based spend limit
    if "used_credits" in data and "monthly_credit_limit" in data:
        credit_limit = data["monthly_credit_limit"]
        used_credits = data["used_credits"]
        if credit_limit:
            percentage = int((used_credits / credit_limit) * 100)
            used = int(used_credits)  # in cents
            limit = credit_limit      # in cents

    # Shape D — claude.ai /api/organizations/{uuid}/usage
    elif "five_hour" in data or "seven_day" in data:
        window = data.get("five_hour") or data.get("seven_day")
        if isinstance(window, dict):
            utilization = window.get("utilization")
            if utilization is not None:
                percentage = int(utilization)
                resets_at = window.get("resets_at")

        # Enterprise variant: windows are null; credits are in extra_usage
        if percentage is None:
            extra = data.get("extra_usage")
            if isinstance(extra, dict) and extra.get("is_enabled"):
                utilization = extra.get("utilization")
                credit_limit = extra.get("monthly_limit")
                used_credits = extra.get("used_credits")
                if utilization is not None:
                    percentage = int(utilization)
                elif credit_limit and used_credits is not None:
                    percentage = int((used_credits / credit_limit) * 100)
                if credit_limit and used_credits is not None:
                    used = int(used_credits)
                    limit = int(credit_limit)

    # Shape A
    elif "usage_percentage" in data:
        raw_pct = data["usage_percentage"]
        # Could be 0.73 (fraction) or 73 (already percent)
        percentage = round(raw_pct * 100) if raw_pct <= 1 else round(raw_pct)
        used = data.get("messages_used")
        limit = data.get("messages_limit")
        resets_at = data.get("resets_at") or data.get("reset_at")

    # Shape B
    elif "message_limit" in data:
        ml = data["message_limit"]
        total = ml.get("total") or ml.get("limit")
        remaining = ml.get("remaining")
        if total and remaining is not None:
            used = total - remaining
            limit = total
            percentage = round((used / total) * 100)
        resets_at = ml.get("resets_at") or ml.get("reset_at")

    # Shape C
    elif "remaining" in data and ("limit" in data or "total" in data):
        total = data.get("limit") or data.get("total")
        remaining = data["remaining"]
        if total:
            used = total - remaining
            limit = total
            percentage = round((used / total) * 100)
        resets_at = data.get("resets_at") or data.get("reset_at")

    if percentage is None:
        raise ValueError(f"Unrecognised usage response shape: {list(data.keys())}")

    return UsageData(
        percentage=max(0, min(100, percentage)),
        used=used,
        limit=limit,
        resets_at=resets_at,
        raw=data,
    )
