# Volvo C3

Volvo C3 and its sibling, Polestar C3 (`ha-polestar-c3`), talk to the same Volvo C3 backend and are kept in step.

## Keeping the two integrations level

When a change touches any of these, make the same change in Polestar C3, or say why it doesn't apply:

- Streams and polling: which data is streamed or polled, stream pacing, rate-limit handling.
- Diagnostics: the keys reported, the event history, what is redacted.
- Files copied between the two (`climate_start.py`, `events.py`, `one_off_timers.py`, `sent_setting.py`, `trips.py`, `zone_only.py`): change both copies together.
- Setup wording, entry titles and device naming.

`scripts/check_parity.py` checks the copied files and the shared diagnostics keys, and runs in CI (`Parity`).
When a change needs both repos, give the branches the same name in each: the check then compares against the
other repo's branch instead of its main branch. Add a new shared file or key to the script's lists in both repos.

Features only one brand's cars or servers have don't need copying: engine start, fuel, the sunroof and the driving
journal (Volvo); the service plan and the live location stream (Polestar).

## Changelog

Write each changelog entry so it stands alone: don't say it matches or copies the other integration.
