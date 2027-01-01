# Climate timers

Turn on the **Climate timers** option in **Settings → Devices & Services → Volvo C3 → Configure**.

With the option on, each timer slot¹ gets a **Climate timer** switch and a **Parking climate timer** calendar. There is also a **Next climate timer** sensor, and the three climate timer actions ([Services](../README.md#services)).

- A switch turns its timer on or off without changing it, as in the app. Its attributes give the time, days, repeat and whether the car has the change yet (`sync_status`).
- Each switch and calendar is named after its timer, as the app lists them (**Climate 07:00 Mon–Fri**, **Climate 16:00 Sun (once)**), and the name follows the timer when it changes. Entity IDs stay `climate_timer_1` and so on.
- Empty slots (**Climate timer 3 (empty)**) are hidden, and show again when a timer is added to them, from the app or with `set_climate_timer`.
- Timer temperature, seat and steering wheel heating and battery preconditioning (**Timer target temperature**, **Timer front left seat heating** and so on) appear only on cars whose record says they have timer settings². They are experimental, as no such Volvo has tried them yet.
- The timers are not read at all while the option is off.

1. As many as the car allows, up to eight. The XC40 allows eight; three if the car doesn't say; none on a car without timers.
2. Not the XC40: it always uses 22°C, and turns seat and steering wheel heating on by itself for a timer when it's cold outside (as the Volvo app's timer info says).

## Cars with one timer

A car that allows one climate timer (such as a Polestar 4) also gets a **Climate timer departure time** entity, a **Climate timer repeat weekly** switch and a switch for each day. Setting the departure time adds the timer if there is none. The day switches are unavailable unless the timer repeats weekly. Experimental: no one-timer car has been seen yet.

## Actions

- `set_climate_timer` adds a new timer in the car's first empty slot, and says so when all slots are in use.
- `change_climate_timer` changes a timer in place; give only what changes. On a car with one timer slot this is how its timer changes, as `set_climate_timer` only adds.
- `delete_climate_timer` deletes a timer.

After a delete, Volvo moves the later timers down a slot to close the gap, so the timer that was in `climate_timer_3` is in `climate_timer_2` afterwards. An automation that names a timer switch by entity ID can end up pointing at a different timer, or an empty slot.

They need the climate timers option turned on. Fields are in **Developer tools → Actions**. To use them from Claude, Gemini or Assist, see [Using with an AI assistant](ai-assistant.md).
