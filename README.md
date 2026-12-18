# Volvo C3 — Home Assistant integration

[![Open your Home Assistant instance and open this repository in the Marketplace (HACS on 2026.10 or older).](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=BeauGiles&repository=ha-volvo-c3&category=integration)
[![Open your Home Assistant instance and start setting up this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=volvo_au)
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Native Home Assistant custom integration for Volvo cars on Volvo's C3 platform, using the same services as the Volvo Cars app. Battery, location, doors, locks, climate, charging settings and more, with commands sent back through the same channel the app uses.

The matching integration for Polestar cars is [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3). The two talk to the same backend and share entity names, states and behaviour.

> [!WARNING]
> **Unofficial and unsupported.** This is a community project. It is **not made, endorsed or supported by Volvo Cars**, and Volvo Cars does not know about it. It uses the same private services as the Volvo Cars app, not Volvo's official API. Volvo can change or block those services at any time, and this integration can stop working without notice.
>
> **Check the official integration first.** If you live in a region supported by Volvo's official API ([supported locations](https://developer.volvocars.com/terms-and-conditions/apis-supported-locations/)), use the official [Volvo integration](https://www.home-assistant.io/integrations/volvo/) built into Home Assistant instead. Use this one only if the official integration isn't available where you live, or doesn't offer what you need.

> [!NOTE]
> **Why "Volvo C3"?** The integration uses Volvo's C3 services, the same ones the Volvo Cars app uses, not Volvo's official public API (which is not available in some countries, including Australia). Nothing in it is specific to one market, so it is named after the platform, like Polestar C3.

## Supported cars

Built and tested on an **Australian Volvo XC40 Recharge (2023)**. The integration uses Volvo's C3 platform, the same one the Volvo Cars app uses, so other Volvo cars on that platform should work, but features differ between models and not every model has been tested. The integration asks the car which features it supports and hides the rest, so a missing entity usually means the car doesn't offer it. For example, the XC40 reports no tyre pressures and no climate settings.

Petrol, diesel and plug-in hybrid cars get fuel sensors and, where the car supports it, engine remote start. A car is taken to have no charging plug (petrol, diesel or mild hybrid) when its record says plain petrol or diesel, or an engine with a battery capacity of 0, or when its first battery read at start-up has no charge level. Its battery and charging entities are then hidden and they aren't read. None of these has been tested on a real car yet, so a report from an owner is especially welcome.

Reports of what works and what doesn't on your model are welcome. Please [open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues).

## Features

Volvo C3 and [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3) talk to the same Volvo Cars C3 platform, so most features are the same. Both READMEs share this table, each with its own integration in the first column.

✅ supported · 🧪 experimental (limited testing: see [TESTING.md](TESTING.md) to help confirm it) · ◐ only on cars that report it · ➖ not available

### Read

| Feature | Volvo C3 | Polestar C3 |
| --- | :---: | :---: |
| State of charge, range | ✅ | ✅ |
| Charging status, power, current, voltage, charger connection | ✅ | ✅ |
| Charging type, charger power status | ✅ | ✅ |
| Time to full charge | ✅ | ✅ |
| Time to charge for trip, time to minimum SoC¹ | 🧪 | 🧪 |
| Charge port², plugged in | ✅ | ✅ |
| Charging schedule overridden³ | ✅ | ✅ |
| Last charging error⁴ | ✅ | ✅ |
| Last command (how the car or Volvo answered the last command sent from Home Assistant: sent or failed with the reason; done or delivered when the reply says so) | ✅ | ✅ |
| Saved charge locations, "at charge location" | 🧪 ◐ | 🧪 ◐ |
| Location, with address | ✅ | ✅ |
| Parked location | ➖ | ✅ |
| Altitude, heading, speed⁵ | ➖ | ◐ |
| Doors (and any door open), windows, bonnet, boot | ✅ | ✅ |
| Sunroof | ◐ | ➖ |
| Central lock, boot lock | ✅ | ✅ |
| Alarm triggered, In use, Online, Connection, unavailable reason | ✅ | ✅ |
| Odometer, trip meters, average consumption, average speed (manual and auto trip) | ✅ | ✅ |
| Fuel amount, fuel level, fuel range, average fuel consumption⁶ | 🧪 | ➖ |
| Outside temperature | ✅ | ✅ |
| Weather condition at the car (cloudy, partly cloudy, sunny, rainy, snowy) | ✅ | ✅ |
| Outside air quality and pollen at the car, as attributes of Weather condition (good, moderate or poor; the index where the provider gives one; PM2.5, PM10, NO₂, O₃, CO, SO₂ with their levels; each pollen type, none to very high). Read hourly | ✅ | ✅ |
| Service required (with urgency), days, distance and engine hours to service | ✅ | ✅ |
| Service plan⁷ | ➖ | 🧪 |
| Tyre warning, per-wheel grades | ◐ | ◐ |
| Per-wheel tyre pressures | ◐ | ◐ |
| 12V battery, brake fluid, washer fluid | ✅ | ✅ |
| Light status: on when any light has failed, with one attribute per light the car reports (`ok`, `failure` or `unknown`): turn indicators, beams, fog, brake, position, daytime running, registration plate and, where the car has them, reverse, cornering, concealable headlamp and side marker lights | ✅ | ✅ |
| Battery thermal event⁸ | 🧪 | 🧪 |
| Cold battery status⁹ | ◐ | ◐ |
| Battery energy available, energy gain when warm, discharge power limit⁹ | 🧪 ◐ | 🧪 ◐ |
| Engine coolant low | ✅ | ✅ |
| Oil level (combustion cars) | ◐ | ➖ |
| Climate active, status and time remaining | ✅ | ✅ |
| Climate action (heating, cooling, ventilating) and why the car stopped or refused it | ✅ | ✅ |
| Engine remote start status, why a start was refused | 🧪 ◐ | ➖ |
| Cabin PM2.5 | ✅ | ✅ |
| Air purification last cycle¹⁰ | ✅ | ✅ |
| Cabin air filter rating (excellent, good, moderate or poor) and a replacement alert at moderate or poor⁹ | 🧪 | ➖ |
| Software version | ✅ | ✅ |
| Software installed (when the current software was installed) | ✅ | ✅ |
| Driving journal: last trip, trips and distance this month (opt in) | ✅ | ➖ |
| VIN, vehicle info, registration plate | ✅ | ✅ |
| Car images (every picture of the car as built, as the app shows it, for Lovelace cards) | ✅ | ✅ |

1. Time to charge for trip is probably set by the car's navigation when the next leg needs a charge (the car's field is the charging time to a target distance). Time to minimum SoC is for the minimum SoC setting of a saved charge location. Neither car has sent a value yet.
2. Charge port is hidden on the Polestar 2, XC40 and C40, where it always reads closed. On a Volvo with an engine it is called Fuel filler flap.
3. On while charging was started now in spite of the charging schedule (the app's Charge now button, or turning on the Charging switch).
4. Which setting the car couldn't apply, and why. Listened for while the car is plugged in and for 5 minutes after a command from Home Assistant.
5. The Polestar 2 does not send them.
6. Petrol and plug-in hybrid cars. Fuel level needs the car to report its tank size.
7. Prepaid service contract: products, end dates and mileage limits.
8. High-voltage battery safety warning.
9. Hidden on cars that do not send it, such as the XC40 and Polestar 2.
10. Start time and air quality index.

### Control

| Feature | Volvo C3 | Polestar C3 |
| --- | :---: | :---: |
| Lock, unlock, lock with reduced alarm | ✅ | ✅ |
| Boot lock (unlock the boot only) | ✅ | ✅ |
| Open and close boot (power tailgate) | ✅ | ✅ |
| Flash lights, horn, lights and horn | ✅ | ✅ |
| Open and close all windows | ✅ | ✅ |
| Open and close the sunroof¹¹ | ✅ | ➖ |
| Start and stop climate | ✅ | ✅ |
| Climate target temperature | ◐ | ◐ |
| Seat and steering wheel heating | 🧪 ◐ | ◐ |
| Engine remote start and stop, run time¹² | 🧪 ◐ | ➖ |
| Air purification | ✅ | ✅ |
| Target SoC, charging amp limit | ✅ | ✅ |
| Target SoC mode (daily, long trip, custom) | 🧪 ◐ | ◐ |
| Charging schedule: switch, start and end times | ✅ | ✅ |
| Actions: start climate with settings, set and clear the charging schedule | 🧪 | ✅ |
| Start and stop charging | ✅ | ✅ |
| Parking climate timers: switches and next timer (opt in) | ✅ | ✅ |
| Parking climate timers: calendars (opt in) | ✅ | ✅ |
| Parking climate timers: temperature, heating, battery preconditioning (opt in) | 🧪 ◐ | ◐ |
| Software update: schedule, install, cancel | 🧪 | ✅ |
| Manage saved charge locations (services) | ➖ | 🧪 ◐ |

11. Cars with an opening sunroof. All Polestars have a fixed glass roof.
12. Petrol, diesel and plug-in hybrid cars that report it. Hidden on electric cars.

### Behaviour

| Feature | Volvo C3 | Polestar C3 |
| --- | :---: | :---: |
| Clear error when a command is refused¹³ | ✅ | ✅ |
| Live updates streamed from the car's cloud | ✅ | ✅ |
| Adaptive polling¹⁴ | ✅ | ✅ |
| Entities hidden for features the car doesn't have | ✅ | ✅ |
| Reconfigure flow, diagnostics download | ✅ | ✅ |
| Demo mode | ➖ | ✅ |
| More than one car (one entry per car) | ✅ | ✅ |

13. Offline, privacy mode, in use, busy or timed out.
14. Polls faster while driving or running the climate, and while charging if the battery isn't streaming.

> [!CAUTION]
> Commands act on a real car. You are responsible for how you use them and for any automations you build on them.

Every command shows an error in Home Assistant when Volvo refuses it or does not answer, and is refused before it is sent while Volvo reports the car offline. (Volvo's server answers HTTP 200 to a command even when the car is offline, so without this check a command could silently do nothing.)

### Entities

| Platform | Examples |
| --- | --- |
| Sensor | State of charge, range, charging status, charger connection, charging type, charger power status, cold battery status, charging power, time to charge for trip and to minimum SoC, climate running status, request type, action and time remaining, engine remote start status and refusal reason (cars with an engine), odometer, trip meters, average speed (manual and auto), fuel amount, fuel level, fuel range and average fuel consumption (cars with an engine), unavailable reason, service sensors, tyre pressures, software version, Software installed, Connection, Vehicle info, VIN, Car images, Last charging error, Last command, Air purification last cycle, Cabin air filter |
| Binary sensor | Online, In use, Any door open, Climate active, Engine coolant low, Plugged in, Charging schedule overridden, Alarm triggered, Tyre warning, Service required, 12V battery status, Brake fluid, Washer fluid, Cabin air filter replacement, Light status, Battery thermal event, At charge location (once a charge location is saved in the app), doors, windows, bonnet, boot, sunroof, charge port (not on an electric XC40 or C40; called Fuel filler flap on cars with an engine) |
| Device tracker | Location |
| Update | Software update (install now; `schedule_ota` and `cancel_ota` services) |
| Lock | Lock, Boot lock |
| Switch | Climate, Charging, Charging schedule, Air purification, Climate timer 1 to 8 (climate timers option) |
| Number | Target SoC, Charging amp limit, Climate target temperature, Engine remote start run time, Timer target temperature (climate timers option, cars with timer settings) |
| Select | Seat and steering wheel heating, Target SoC mode (cars with presets, not the XC40), timer heating and battery preconditioning (climate timers option, cars with timer settings) |
| Button | Flash lights, Horn, Lights and horn, Lock with reduced alarm, Open and Close windows, Open and Close sunroof, Open and Close boot, Engine remote start and stop, Refresh |
| Time | Charging schedule start and end |
| Calendar | Parking climate timer slots, up to eight (climate timers option; in the Configuration category) |

Entity IDs come from the device name when the car is first added: the model and the last 6 characters of the VIN, for example `sensor.xc40_123456_state_of_charge`. They never depend on the registration plate, which is shown on the Vehicle info sensor. Which entities appear depends on what the car supports. The **Online** sensor says whether the car can receive commands now, and **Connection** reads "Online", "In use" while the car is being driven (as the Volvo app shows), or a short "Offline: reason", with the full explanation and the time the car went offline as attributes.

## Install

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=BeauGiles&repository=ha-volvo-c3&category=integration)

### Home Assistant 2026.11 or newer (Marketplace)

From 2026.11, HACS is built into Home Assistant as the **Marketplace**. The first badge at the top opens this repository in the Marketplace: select **Install**, and setup starts straight away.

Without the badge:

1. Go to **Settings → Marketplace**. (Administrators only, and GitHub must be connected to add a repository.)
2. In the upper-right corner, select **Add from link**.
3. Under **GitHub link**, enter `BeauGiles/ha-volvo-c3` and select **Add**. If you're asked for a **Type**, choose **Integration**.
4. Open **Volvo C3** and select **Install**. Setup starts without a restart. If it doesn't, go to **Settings → Devices & Services → Add Integration → Volvo C3**.

If Home Assistant needs a restart, it says so under **Settings → System → Repairs**.

### Home Assistant 2026.10 or older (HACS)

Requires [HACS](https://hacs.xyz/). The first badge at the top adds this repository to HACS. Once it is installed, the second one starts setup.

1. In HACS, open **⋮ → Custom repositories**.
2. Add `https://github.com/BeauGiles/ha-volvo-c3` with category **Integration**.
3. Find **Volvo C3** in HACS and select **Download**.
4. Restart Home Assistant.
5. Go to **Settings → Devices & Services → Add Integration → Volvo C3**.

### Manual

1. Copy `custom_components/volvo_au/` into your Home Assistant `config/custom_components/`.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration → Volvo C3**.

### Updating

> [!IMPORTANT]
> After updating, **restart Home Assistant**. A reload is not enough. Read the [changelog](CHANGELOG.md) first, because some updates change sensor states or remove entities.

## Sign in

Before you start, add the car to your Volvo ID in the Volvo Cars app.

> [!TIP]
> **Use a second Volvo ID if you can.** Invite it to the car as a key user from the owner's app (it's paired with a QR code), and use it only for Home Assistant. That keeps Home Assistant's sign-in apart from the one on your phone.

1. When setup asks how to sign in, choose **Sign in here with email and password**.
2. Enter your Volvo ID email and password. The password is sent only to Volvo, and isn't saved.
3. Enter the one-time code Volvo emails you.
4. If the account has more than one car, choose which to add. To add another later, run setup again.

You'll see the same choice if Home Assistant asks you to sign in again, or if you change the account: **Settings → Devices & Services → Volvo C3**, then **⋮ → Reconfigure** next to the car. Both keep your entities and their history, as long as the account has the same car.

### Sign in with a web browser instead

Use this if the email and password don't work, or if you'd rather not type your Volvo password into Home Assistant. You sign in on Volvo's own page, then copy the address it ends on. You need **Chrome or Edge** on a computer, as Safari doesn't show that address.

<details>
<summary>Show the steps</summary>

1. In Home Assistant, choose **Sign in with a web browser** and copy the address of the sign-in link (right-click it). Leave the dialog open.
2. In Chrome or Edge, open a new tab, then open **DevTools** (F12, or ⌥⌘I on a Mac).
3. On the **Network** tab, tick **Preserve log**.
4. Paste the address into that tab and sign in, including the one-time code.
5. The page goes blank or shows an error. That's expected: Volvo is trying to open its phone app. In the Network tab, find the last entry, `callback?code=…`, usually in red.
6. Right-click it and choose **Copy → Copy URL**. It starts with `volvooncall://auth/callback?code=`.
7. Paste it into Home Assistant.

If you close the dialog and start again, use the new link. An address from an earlier attempt won't work.

<img src="docs/images/devtools-callback.png" alt="Chrome DevTools on the Network tab with Preserve log ticked, showing the failed volvooncall:// callback entry and its Request URL" width="75%">

</details>

## Options

Open **Settings → Devices & Services → Volvo C3 → Configure**.

| Option | Default | What it does |
| --- | --- | --- |
| Idle poll interval | 600 seconds (60 to 86400) | How often data that isn't streamed is read while the car isn't in use. |
| Active poll interval | 120 seconds (30 to 3600) | Used instead while the car is active (see below). Never slower than the idle interval. |
| Settings check interval | 30 minutes (5 to 60) | How often charge and timer settings are read while parked and unplugged (every 5 minutes while in use or plugged in). A change made in Home Assistant shows at once; one made in the Volvo app shows within this time. |
| Live updates | On | Keep streams open so changes arrive as they happen. Off polls only. |
| Driving journal | Off | Adds **Last trip**, **Trips this month** and **Distance this month**, and the `get_trips` and `get_trips_summary` actions. Off by default because trips include where you drove. The journal must also be turned on in the Volvo app. |
| Climate timers | Off | The car's parking climate timers. See [Climate timers](#climate-timers). |

Before 0.5.14 the poll defaults were 300 and 60 seconds; a value you saved yourself is kept.

The car counts as active while charging (unless a battery stream already pushes the charge level), with a door or window open, with the climate on, while in use (usage mode Convenience, Active, Driving, Engine on or Engine off), and for 5 minutes after a trip. Being unlocked, plugged in or Inactive (which both cars report while charging) does not count.

### Climate timers

With the option on, each timer slot¹⁵ gets a **Climate timer** switch and a **Parking climate timer** calendar. There is also a **Next climate timer** sensor, and the three [climate timer actions](#services).

- A switch turns its timer on or off without changing it, as in the app. Its attributes give the time, days, repeat and whether the car has the change yet (`sync_status`).
- Each switch and calendar is named after its timer, as the app lists them (**Climate 07:00 Mon–Fri**, **Climate 16:00 Sun (once)**), and the name follows the timer when it changes. Entity IDs stay `climate_timer_1` and so on.
- Empty slots (**Climate timer 3 (empty)**) are hidden, and show again when a timer is added to them, from the app or with `set_climate_timer`.
- Timer temperature, seat and steering wheel heating and battery preconditioning (**Timer target temperature**, **Timer front left seat heating** and so on) appear only on cars whose record says they have timer settings¹⁶. They are experimental, as no such Volvo has tried them yet.
- The timers are not read at all while the option is off. If you used a timer calendar before 0.5.16b6, the option was turned on for you.

15. As many as the car allows, up to eight. The XC40 allows eight; three if the car doesn't say; none on a car without timers.
16. Not the XC40: it always uses 22°C, and turns seat and steering wheel heating on by itself for a timer when it's cold outside (as the Volvo app's timer info says).

### How updates work

Battery, doors and locks and more are streamed in real time, so polling mainly covers the rest. If Volvo only ever sends one reading for a service, that service falls back to polling by itself. Once a stream has actually pushed an update (`pushes_updates` in diagnostics), what it delivers is polled only every 30 minutes as a safety net.

Volvo ends each stream after about 2 minutes, and each reconnect is a request, so streams reconnect only as often as they need to:

| When | Streams reconnect |
| --- | --- |
| Something happens (a door, unlock, plug in, end of a trip, a command) | At once |
| In use | At once, except odometer, climate and air purification, which only change at the start or end of a trip: they wait until the trip ends |
| Parked | After 5 minutes |
| Always: doors and locks (the lookout) | After 30 seconds, so a door, unlock, lock or the alarm shows within about 30 seconds and wakes the rest |

A connection that times out after a quiet spell reconnects at once. One that stays open but delivers nothing for three idle intervals (30 minutes by default) is restarted after the next poll.

Data that changes slowly is read less often than the poll:

| Data | How often |
| --- | --- |
| Weather and health | Every 15 minutes (5 while in use) |
| Fuel | Every 15 minutes (every poll while in use, and for 5 minutes after a trip) |
| Charge and climate timer settings | The Settings check interval while parked and unplugged; every 5 minutes while in use or plugged in |
| Parked location | Polled, not streamed: every 15 minutes (every poll while in use, and 1 and 3 minutes after a trip ends) |
| Charge now override | Every poll while plugged in, hourly otherwise |
| Software updates, outside air quality and pollen | Hourly |
| Car record (capabilities) | Daily |

- **Refresh** reads all of it at once.
- After a command, only what that command changes is re-read, at 3, 5, 10, 15, 30 and 60 seconds, stopping as soon as the car reports the change.
- A car that reports it is unreachable (power saving or no internet) for an hour is polled at three times the idle interval (at most every 30 minutes).
- If Volvo answers "too many requests", polling pauses for 5 minutes, doubling each time it happens again, up to an hour.
- Diagnostics show, per stream, whether a connection is open, how many readings arrived and when the last one did, and count the requests made per API method since setup, with a daily rate after the first hour.

> [!NOTE]
> None of this polling wakes the car. Volvo's cloud reads cached telemetry that the car pushes opportunistically.

## Services

Fields are in **Developer tools → Actions**.

| Action | What it does | Target |
| --- | --- | --- |
| `volvo_au.start_climate`¹⁷ | Start the climate now. Temperature and seat and steering wheel heating are only for cars that take them when the climate is started remotely¹⁸; anything left out uses the car's climate settings in Home Assistant, and a setting the car doesn't take is refused. Unlike the **Climate** switch it is sent while the climate runs too, so it can change the settings. | The car or any of its entities |
| `volvo_au.set_charge_timer`¹⁷ | Set the charging schedule in one call: start, stop and on or off. Only the fields you give change. | The car or any of its entities |
| `volvo_au.clear_charge_timer`¹⁷ | Switch the charging schedule off, so the car charges whenever it's plugged in. The car keeps the times. | The car or any of its entities |
| `volvo_au.schedule_ota` | Schedule the waiting software update to install after a delay in minutes. | **Software update** |
| `volvo_au.cancel_ota` | Cancel a scheduled software update. | **Software update** |
| `volvo_au.get_trips` | List trips for a period, optionally with coordinates. Needs the driving journal option. | One of the integration's sensors |
| `volvo_au.get_trips_summary` | Totals for a period. Needs the driving journal option. | One of the integration's sensors |
| `volvo_au.set_climate_timer` | Add a new timer: ready time (when you plan to leave; the car is ready by then), days, repeat weekly (off runs it once, on the next of the days) and on or off. It always adds, in the car's first empty slot, and says so when all slots are in use. | The car or any of its entities |
| `volvo_au.change_climate_timer` | Change a timer in place. Give only what changes. On a car with one timer slot this is how its timer changes, as `set_climate_timer` only adds. | A **Climate timer** switch or timer calendar |
| `volvo_au.delete_climate_timer` | Delete a timer.¹⁹ | A **Climate timer** switch |

17. Experimental.
18. Not the XC40.
19. Volvo then moves the later timers down a slot to close the gap, so the timer that was in `climate_timer_3` is in `climate_timer_2` afterwards. An automation that names a timer switch by entity ID can end up pointing at a different timer, or an empty slot.

The three climate timer actions need the climate timers option turned on.

Using Claude, Gemini or Home Assistant Assist with the timers and climate: see [Using with an AI assistant](docs/ai-assistant.md), with a prompt to paste and an example script.

## Dashboard card

[Volvo Car Card](https://github.com/BeauGiles/ha-volvo-card) shows the car on a dashboard the way the app does: its own pictures in its own colour, battery and range, what's open, charging, climate, climate timers, the outside weather and the main controls. It's made for this integration (climate timers and the outside weather need 0.6.0 or later). Install it from HACS as a custom repository, category *Dashboard*.

<img src="https://raw.githubusercontent.com/BeauGiles/ha-volvo-card/main/assets/screenshot-xc40.jpg" alt="XC40 cards: charging from behind with the cable plugged in, and the overhead view with a door and the boot open" width="420">

## Notifications and Live Activities

Example automations for a charging and a climate (preconditioning) Live Activity on iOS and Android: see [docs/live-activities.md](docs/live-activities.md).

## FAQ

**Which cars have been tested?**

| Car | Market | Reported by | Notes |
| --- | --- | --- | --- |
| XC40 Recharge (2023, electric) | Australia | maintainer | Everything in the tables above except where marked ➖ or ◐ |

Other Volvo cars on the C3 platform should work. [Open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues/new/choose) with **Car report** to add yours.

**An entity is missing, or says "Disabled by integration".**
The integration hides entities for features the car says it doesn't have, or that it never sends data for. For example, an XC40 sends no cold battery status and no tyre pressures, so those are disabled. They are disabled, not deleted, and come back by themselves if the car starts sending the data. See [Supported cars](#supported-cars).

**Does this wake the car or drain the 12V battery?**
No. Polling reads what Volvo's cloud already has; the car sends updates when it chooses. Only commands (lock, climate, charging and so on) reach the car itself.

**How can I tell AC from DC charging?**
The **Charging type** sensor reads None, AC, DC or Wireless. **Charger power status** says whether the charger is supplying power.

**Can I use this alongside the official Volvo integration?**
Yes. They use different domains (`volvo` and `volvo_au`), so both can be set up at once. The official one only works where Volvo's public API is offered (see the warning at the top), and should be your first choice there.

**Why is the domain `volvo_au`?**
The integration started as an Australian-market project. Nothing in it is specific to Australia any more, but the domain stays, because changing it would change every entity ID.

**What does the diagnostics download leave out?**
The VIN (replaced everywhere it appears), registration plate, location, sign-in tokens and keys, battery pack serial number and Plug & Charge ID.

**A command failed.**
Volvo refuses a command in some situations, for example when the car is offline, being driven, or already busy. The error in Home Assistant says which, where Volvo tells us. Try again in a few minutes.

**I can't sign in.**
If Home Assistant says Volvo refused the sign-in, or that it didn't go as expected, [sign in with a web browser](#sign-in-with-a-web-browser-instead) instead. If Volvo's page says "We're sorry! An error has occurred" after the one-time code, close the tab and start again from a new link. If it keeps happening, [open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues) with the error, but leave out your password, the one-time code and anything after `code=`.

**Something stopped working.**
Download diagnostics from **Settings → Devices & Services → Volvo C3 → ⋮ → Download diagnostics** and attach it to an issue. Download it straight after the problem if you can: it includes an **event history** of the last 24 hours (streams connecting and closing, usage mode changes, poll interval changes and more, up to 5,000 lines), so it shows what led up to it, with no need to turn on debug logging first. It also shows each stream's status and what the car doesn't support.

## For developers

The code that speaks to Volvo's servers is in `custom_components/volvo_au/volvo_api.py`. It talks to the same backend the Volvo Cars iOS app uses. Run `uv run --with pytest --with voluptuous --with python-dateutil pytest -q` for the tests. A design for sharing the backend code with Polestar C3 is in [docs/design-shared-c3-library.md](docs/design-shared-c3-library.md). [docs/backends.md](docs/backends.md) covers the C3 backend and why Volvo has no PCCS.

## Credits

This started as a fork of [seiken27/ha-volvo-au](https://github.com/seiken27/ha-volvo-au) (MIT), which worked out the Volvo ID sign-in and the C3 services for Australian Volvo EVs, and has since been reworked. [Compared to upstream](docs/compared-to-upstream.md) lists what's different. Thanks to its author, and to:

- [volvo2mqtt](https://github.com/Dielee/volvo2mqtt) (MIT) by Linus Dietz and contributors. The email and password sign-in is adapted from its sign-in code, written by Barry Jarman.
- [John White](https://github.com/johnpwhite), for the window, boot and charging commands, the Online sensor and clear errors when a command fails.
- [ericyew](https://github.com/ericyew/unofficial-polestar-api) (MIT), for what the replies to charging commands mean, and a fix for live updates.
- [Hisingen](https://github.com/NicolasKheirallah/Hisingen) (MIT), for the units of the battery energy sensors.
- Everyone who has reported an issue or tested on their own car.

See the [changelog](CHANGELOG.md) for what changed.

## ☕ Support

If this saved you some time and you'd like to support me, you can leave a tip at [b3.au/tip-jar](https://b3.au/tip-jar).

## License

MIT: see [LICENSE](./LICENSE). The sign-in code adapted from volvo2mqtt keeps its own MIT notice, in [signin.py](custom_components/volvo_au/signin.py).

## Disclaimer

This project is independent. It is not affiliated with, authorised by, endorsed by or supported by Volvo Cars or any of its subsidiaries. "Volvo" and related names and logos are trademarks of their owners and are used only to say which cars this works with.

> [!WARNING]
> **Unofficial access.** It was built by reverse engineering how the Volvo Cars app talks to Volvo's servers. It does not use Volvo's published API. Volvo can change that at any time, with no warning and no migration path.

- **Terms of service.** Using it may breach the Volvo Cars terms of service in some regions, and could lead to your account being limited or blocked. Consider using a secondary account that has been given access to your car, not your main one.
- **It controls a real car.** Commands such as lock, unlock, start climate and start charging act on your actual vehicle. You are responsible for how you use them, and for automations you build on them. Do not rely on this for anything safety critical.
- **Your credentials.** Sign-in tokens are stored in your Home Assistant configuration. Protect your Home Assistant backups and access accordingly.
- **No warranty and no support from Volvo.** Use it at your own risk. It is provided as is, as set out in the licence. The authors are not responsible for any consequences of using it, including vehicle malfunctions, warranty implications or account restrictions. **Please do not contact Volvo Cars or your dealer for help with this integration**; open an issue here instead.

### Official options

If you live in a region supported by Volvo's official API, the built-in Home Assistant [Volvo integration](https://www.home-assistant.io/integrations/volvo/) is the supported way to connect your car. Check the [supported locations](https://developer.volvocars.com/terms-and-conditions/apis-supported-locations/). This integration exists for people outside those regions, or who need something the official one doesn't provide.
