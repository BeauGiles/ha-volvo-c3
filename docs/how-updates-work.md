# How updates work

How Volvo C3 keeps Home Assistant up to date while making as few requests as it can. The intervals are set in [Options](../README.md#options).

Battery, doors and locks and more are streamed in real time, so polling mainly covers the rest. If Volvo only ever sends one reading for a service, that service falls back to polling by itself. Once a stream has actually pushed an update (`pushes_updates` in diagnostics), what it delivers is polled only every 30 minutes as a safety net.

Volvo ends each stream after about 2 minutes, and each reconnect is a request, so streams reconnect only as often as they need to:

| When | Streams reconnect |
| --- | --- |
| Something happens (a door, unlock, plug in, end of a trip, a command) | At once, and for 3 to 5 minutes after |
| In use | At once, except odometer, climate and air purification, which only change at the start or end of a trip: they wait until the trip ends |
| Charging, with nothing else happening | Battery and climate at once; the rest as when parked |
| Parked | After 5 minutes; odometer and air purification after 15; battery after 30 seconds and climate after 1 minute, so plugging in or starting climate from the app shows soon after |
| Always: doors and locks (the lookout) | After 30 seconds, so a door, unlock, lock or the alarm shows within about 30 seconds and wakes the rest |

The charging error stream is only open for 5 minutes after the car is plugged in and after a command, since an error is only sent at the moment a change fails.

A connection that times out after a quiet spell reconnects at once. One that stays open but delivers nothing for three idle intervals (30 minutes by default) is restarted after the next poll.

Data that changes slowly is read less often than the poll:

| Data | How often |
| --- | --- |
| Weather and health | Every 15 minutes (5 while in use) |
| Fuel | Every 15 minutes (every poll while in use, and for 5 minutes after a trip) |
| Charge and climate timer settings | The **Settings check interval** option while parked and unplugged; every 5 minutes while in use or plugged in |
| Parked location | Polled, not streamed: every 30 minutes, and 1 and 3 minutes after a trip ends¹ |
| Charge now override | Every poll while plugged in, hourly otherwise |
| Software updates, outside air quality and pollen | Hourly |
| Car record (capabilities) | Daily |

1. Under a minute of driving counts as a trip only once the odometer has moved.

- **Refresh** reads all of it at once, apart from readings the car has answered "not supported" to.
- After a command, only what that command changes is read again: after 3 seconds, then up to five more times over about 2 minutes, stopping as soon as the car reports a change.
- A reading the car answers "not supported" (Target SoC and Charge current limit on an S60) is asked for once, then once a day. This isn't kept across restarts.
- The **Last successful update** sensor (off by default) shows when a poll last got an answer, even with nothing new. Live updates don't move it, only polls.
- A car that reports it is unreachable (power saving or no internet) for an hour is polled at three times the idle interval (at most every 30 minutes).
- If Volvo answers "too many requests", polling pauses for 5 minutes, doubling each time it happens again, up to an hour.

> [!NOTE]
> None of this polling wakes the car. It reads what Volvo's cloud already has, which the car sends when it chooses.

For what one car actually did, see [Diagnostics](diagnostics.md): its event history shows each pushed change, stream failure and poll interval change, and it counts every connection.
