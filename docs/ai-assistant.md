# Using Volvo C3 with an AI assistant

This page is for Claude, Gemini, Home Assistant Assist or any other assistant that can read your entities and call actions. It says which entities to read, which actions to call and what the answers mean, so the assistant doesn't guess. Paste the block under [A prompt to paste](#a-prompt-to-paste) into the assistant's instructions.

Entity IDs follow your car's name (`switch.garage_xc40_climate_timer_1` here for a car called XC40) and are not the same on every install. Ask the assistant to look them up (the integration's entities all belong to one device) rather than typing them from this page.

## What to read

| What | Entity |
|---|---|
| Is the climate running, and what is it doing | **Climate** switch (`on` while it runs). Its attributes `action` (heating, cooling or ventilating), `start_reason`, `started_at`, `ends_at`, `target_temperature` and `runtime_left_minutes` describe the run, and are left out while it is off. **Climate action** sensor says the same: off, heating, cooling or ventilating. |
| Why a climate didn't start | The Climate switch's `errors` and `warnings` attributes (for example `battery_low`, `not_connected_to_power`) and **Last command**, which turns to `failed` about 2 minutes after a start the car never acted on. |
| The climate timers | One **Climate timer** switch per slot. A slot that holds a timer is named after it (**Climate 07:00 Mon–Fri**, **Climate 16:00 Sun (once)**); an empty slot is **Climate timer 3 (empty)**. Attributes: ready time, days, repeat and `sync_status`. |
| When the car is next ready | **Next climate timer** sensor: a time, with that timer's details as attributes. |
| Whether a change reached the car | `sync_status` on the timer switch: `synced`, or `pending` until the car has the change. **Last command** shows how the car answered the last command sent from Home Assistant: Done, Delivered, Sent or Failed, with the command and, when it failed, the reason. Changes made in the Volvo app don't show there. |
| The charging schedule | **Charging schedule** switch and its start and stop **Time** entities. The switch's `sync_status` is `syncing` until the car has a change. |

The **Climate timers** option (Settings, Devices & services, Volvo C3, Configure) must be on, or there are no timer entities and the timer actions refuse. Empty slots are hidden, so an assistant that only sees visible entities can't find them; it doesn't need to, see the next section.

## What to call

| Action | Does |
|---|---|
| `volvo_au.set_climate_timer` | Adds a new timer in the car's first empty slot. Target the car or any of its entities (the Climate switch is a good one). Fields: `ready_at` (when you plan to leave; the car is ready by then), `weekdays` (list, for example `[monday, friday]`), `repeat` (default off: it runs once, on the next of those days) and `activated` (default on). It always adds. When all slots are in use it says so, and a timer has to be deleted first. |
| `volvo_au.change_climate_timer` | Changes a timer in place. Target a Climate timer switch. Give only what changes: `ready_at`, `weekdays`, `repeat` or `activated`. Use this, not delete and set, to move a timer. |
| `volvo_au.delete_climate_timer` | Deletes the timer of a Climate timer switch. |
| `switch.turn_on` / `switch.turn_off` on a **Climate timer** switch | Switches a timer on or off without changing it. |
| `switch.turn_on` / `switch.turn_off` on the **Climate** switch | Starts or stops the climate now. A stop sent just after a start is sent again if the car starts anyway, and a start the car doesn't act on is sent once more after 20 seconds. |

A Polestar 2 and an XC40 always use 22°C and can't be given a temperature or seat heating from Home Assistant. Cars that allow it have a **Climate target temperature** number and seat and steering wheel heating selects, which an assistant can set before starting the climate. A one-off timer (`repeat` off) is switched off by the car once it has run, and it can take a minute or so for Home Assistant to show it.

Commands go to a real car. An assistant should say what it is about to start, change or delete, and do it only when you asked.

## Deleting a timer renumbers the others

Volvo closes the gap when a timer is deleted: the timer that was in `climate_timer_3` is in `climate_timer_2` afterwards. An assistant that remembers an entity ID from before a delete can end up changing a different timer, or an empty slot. Read the switches again after every delete, and never delete two timers in one go by entity ID, delete the highest slot first.

## Checking a change

After any change: read the timer switch again, check that `sync_status` is `synced`, and read **Last command**. If it says Failed, the reason is in its attributes. If it still says `pending` after a few minutes, press the car's **Refresh** button (it reads everything at once) and look again. A change made in the Volvo app shows in Home Assistant within the Settings check interval (30 minutes by default), or at once after Refresh.

## A prompt to paste

```text
You can control a Volvo car through the Home Assistant integration "Volvo C3" (domain volvo_au).

Rules:
- Find the car's entities from its device; never invent an entity ID.
- Timers: use the Climate timer switches (one per slot, named after their timer; an empty slot is "Climate timer N (empty)").
  To add a timer call volvo_au.set_climate_timer targeting the car's Climate switch, with ready_at (when I plan to leave),
  weekdays and repeat. It uses the first empty slot by itself. To change one call volvo_au.change_climate_timer on its switch
  with only the fields that change. To remove one call volvo_au.delete_climate_timer on its switch.
- One-off timers (repeat off) switch themselves off after they run. That is normal.
- After every change, read the timer switch's sync_status (synced, or pending) and the Last command sensor, and tell me
  what they say. Failed means the car or Volvo refused it; give the reason from Last command.
- The Climate action sensor says off, heating, cooling or ventilating while the climate runs. The Climate switch's
  start_reason says what started it (timer, now_from_remote, now_from_hmi, keep_climate).
- A Polestar 2 and an XC40 always use 22°C; don't offer to set a temperature or seat heating for them.
- Say what you are about to start, change or delete before you do it.
```

## An example script for Assist

Assist can run scripts that you expose to it. This one adds a climate timer from a spoken request such as "warm the car for 7:30 on weekdays". Replace the entity with your car's Climate switch.

```yaml
script:
  add_car_climate_timer:
    alias: Add a car climate timer
    description: Adds a parking climate timer to the car. ready_at is when I plan to leave.
    fields:
      ready_at:
        description: Time the car should be ready, for example 07:30:00
        example: "07:30:00"
        selector:
          time:
      weekdays:
        description: Days of the week, for example [monday, tuesday]
        example: [monday, tuesday, wednesday, thursday, friday]
        selector:
          select:
            multiple: true
            options: [monday, tuesday, wednesday, thursday, friday, saturday, sunday]
      repeat:
        description: Run every week on these days. Off runs it once.
        default: false
        selector:
          boolean:
    sequence:
      - action: volvo_au.set_climate_timer
        target:
          entity_id: switch.xc40_climatization
        data:
          ready_at: "{{ ready_at }}"
          weekdays: "{{ weekdays }}"
          repeat: "{{ repeat }}"
```

Expose the script to Assist (Settings, Voice assistants, Expose). Then read the result back, as above.
