"""Volvo's C3 host lookup (``cnepmob.volvocars.com``), as Polestar C3 and the Volvo Cars app do it.

Pure Python (no Home Assistant or HTTP imports) so it can be tested on its own.

The integration uses the host the lookup gives, and falls back to the built-in API_BASE (const.py) if the lookup
fails or gives something unexpected (issue #172). The answer is shown in diagnostics.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

URL = "https://cnepmob.volvocars.com/"
ACCEPT = "application/volvo.cloud.cnepmob.v1+json"


def _environment(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out = {key: value.get(key) for key in ("url", "grpcHost", "grpcPort", "grpcKeepAliveTime") if key in value}
    return out or None


def summary(reply: Any, api_base: str) -> dict[str, Any]:
    """What the lookup says: the C3 and location (LBS) environments, and whether C3 matches the host in use."""
    if not isinstance(reply, dict):
        return {"ok": False, "error": "unexpected reply", "reply_type": type(reply).__name__}
    c3 = _environment(reply.get("c3"))
    url = (c3 or {}).get("url")
    return {
        "ok": c3 is not None,
        "c3": c3,
        "c3_lbs": _environment(reply.get("c3Lbs")),
        "other_keys": sorted(k for k in reply if k not in ("c3", "c3Lbs")),
        "in_use": api_base,
        "matches_in_use": (url.rstrip("/") == api_base.rstrip("/")) if isinstance(url, str) else None,
    }


def base_url(result: dict[str, Any]) -> str | None:
    """The C3 base URL from a summary, if it's an https Volvo Cars host; else None (use the built-in one)."""
    if not result.get("ok"):
        return None
    url = (result.get("c3") or {}).get("url")
    if not isinstance(url, str):
        return None
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host.endswith(".volvocars.com") or parsed.path.strip("/"):
        return None
    return f"https://{parsed.netloc}"
