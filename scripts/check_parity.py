"""Fail when Polestar C3 and Volvo C3 drift apart where they should match.

    python3 scripts/check_parity.py <this integration's component dir> <the other's component dir>

Checks that the files both copy are identical, and that both report the shared diagnostics keys. The same script
is in both repos; CI checks each repo out against the other's main branch.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Files copied between the two integrations: change both together.
SHARED_FILES = ("climate_start.py", "events.py", "one_off_timers.py", "sent_setting.py", "trips.py", "zone_only.py")

# Diagnostics keys both integrations report (anywhere in the component's Python), so car reports read the same.
SHARED_DIAGNOSTICS_KEYS = (
    "api_calls",
    "c3_discovery",
    "car_record",
    "charging_error_listener",
    "climate_timers",
    "event_history",
    "extra_reads",
    "last_command",
    "last_line_at",
    "live_updates",
    "proven",
    "pushes_updates",
    "sections_without_data",
    "seconds_since_poll_read",
    "slow_readers_in_use_mode",
    "stream_pacing",
    "too_many_requests",
    "unsupported_commands",
    "unsupported_fetches",
    "unsupported_streams",
)


def _source(component: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(component.rglob("*.py")) if "vendor" not in p.parts)


def main(this: Path, other: Path) -> int:
    problems = []
    for name in SHARED_FILES:
        a, b = this / name, other / name
        if not a.is_file() or not b.is_file():
            problems.append(f"{name}: missing in {'this' if not a.is_file() else 'the other'} integration")
        elif a.read_bytes() != b.read_bytes():
            problems.append(f"{name}: differs between the two integrations; copy the change across")
    sources = {"this": _source(this), "the other": _source(other)}
    for key in SHARED_DIAGNOSTICS_KEYS:
        for side, text in sources.items():
            if f'"{key}"' not in text:
                problems.append(f'diagnostics key "{key}" missing in {side} integration')
    for problem in problems:
        print(f"parity: {problem}")
    if not problems:
        print(f"parity: OK ({len(SHARED_FILES)} shared file(s), {len(SHARED_DIAGNOSTICS_KEYS)} diagnostics keys)")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
