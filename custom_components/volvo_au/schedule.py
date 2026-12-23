"""Volvo C3 charge schedule helpers."""

from __future__ import annotations

from typing import Any


def charge_timer(snap: dict[str, Any]) -> dict[str, Any] | None:
    """The charging schedule as the app shows it: a change the car hasn't confirmed yet, else the car's own.

    A change waits in ``pendingGlobalChargeTimer`` (sync status SYNCING) until the car wakes and takes it, which took
    3.5 minutes on a parked XC40 (6 December). Reading only ``globalChargeTimer`` showed the old time meanwhile, and
    changing the other end of the window then sent the old time back.
    """
    reply = snap.get("global_charge_timer") or {}
    return reply.get("pendingGlobalChargeTimer") or reply.get("globalChargeTimer") or None


NOT_READ = (
    "The charging schedule hasn't been read from the car yet. Nothing was sent. Try again shortly, or give both "
    "times in the Set charging schedule action."
)


def current_schedule(snap: dict[str, Any]) -> dict[str, Any] | None:
    """Return {enabled, start_h, start_m, end_h, end_m} or None if not yet polled."""
    gct = charge_timer(snap)
    if not gct:
        return None
    start = gct.get("start") or {}
    stop = gct.get("stop") or {}
    return {
        "enabled": bool(gct.get("activated")),
        "start_h": int(start.get("hour", 0) or 0),
        "start_m": int(start.get("minute", 0) or 0),
        "end_h": int(stop.get("hour", 0) or 0),
        "end_m": int(stop.get("minute", 0) or 0),
    }
