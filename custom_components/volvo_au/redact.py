"""Remove personal data from a Volvo snapshot before it is put in a diagnostics download.

Pure Python (no Home Assistant imports) so it can be tested on its own.
"""

from __future__ import annotations

from typing import Any

# Whole values replaced when the key is exactly one of these (lower case).
_REDACT_KEYS = {
    "vin", "id", "refresh_token", "dpop_private_key_pem", "id_token", "app_installation_id",
    "registrationplate", "registration_plate", "latitude", "longitude", "altitude", "heading",
    "batterypackserialnumber", "plugandchargepcid", "nickname", "locationalias", "locationid", "streetaddress", "streetname", "streetnumber", "postalcode", "city", "name", "usernotes", "notes",
    # A trip's places as journal.py names them, and its coordinates.
    "street", "postal_code", "region", "start_latitude", "start_longitude", "end_latitude", "end_longitude",
}
REDACTED = "**REDACTED**"
# In this section "name" is a pollutant or pollen type (PM2.5, Grass), not a person or place.
_AIR_QUALITY_KEY = "air_quality"


def vin_tail(vin: Any) -> str:
    """The last 6 characters of the VIN, for logs: enough to tell two cars apart, and already in the device name."""
    return str(vin or "?")[-6:]


def redact(
    value: Any, *, vin: str | None = None, secrets: tuple[str, ...] = (), keep: frozenset[str] = frozenset()
) -> Any:
    """A copy of ``value`` with sensitive keys blanked, and the VIN and ``secrets`` removed from every string.

    ``secrets`` catches identifiers in raw replies, where keys are only field numbers (``unknown_3``). ``keep`` names
    keys that are safe in this part of the data.
    """
    if isinstance(value, dict):
        return {
            k: REDACTED if str(k).lower() in _REDACT_KEYS - keep else redact(
                v, vin=vin, secrets=secrets, keep=keep | {"name"} if k == _AIR_QUALITY_KEY else keep
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v, vin=vin, secrets=secrets, keep=keep) for v in value]
    if isinstance(value, str):
        if vin and vin in value:
            value = value.replace(vin, "<VIN>")
        for secret in secrets:
            if secret and len(secret) >= 4 and secret in value:
                value = value.replace(secret, REDACTED)
    return value
