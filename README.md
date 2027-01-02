# Volvo C3 for Home Assistant

[![Open your Home Assistant instance and open this repository in the Marketplace (HACS on 2026.10 or older).](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=BeauGiles&repository=ha-volvo-c3&category=integration)
[![Open your Home Assistant instance and start setting up this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=volvo_au)
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Native Home Assistant custom integration for Volvo cars on Volvo's C3 platform, using the same services as the Volvo Cars app. Battery, location, doors, locks, climate, charging settings and more, with live updates streamed from the car's cloud and commands sent back through the same channel.

The matching integration for Polestar cars is [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3). The two talk to the same backend and share entity names, states and behaviour.

For a dashboard, use [Volvo Car Card](https://github.com/BeauGiles/ha-volvo-card), which works with this integration and shows the car the way the app does. See [Dashboard card](#dashboard-card).

> [!WARNING]
> **Unofficial and unsupported.** This is a community project. It is **not made, endorsed or supported by Volvo Cars**, and Volvo Cars does not know about it. It uses the same private services as the Volvo Cars app, not Volvo's official API. Volvo can change or block those services at any time, and this integration can stop working without notice.
>
> **Check the official integration first.** If you live in a region supported by Volvo's official API ([supported locations](https://developer.volvocars.com/terms-and-conditions/apis-supported-locations/)), use the official [Volvo integration](https://www.home-assistant.io/integrations/volvo/) built into Home Assistant instead. Use this one only if the official integration isn't available where you live, or doesn't offer what you need.

> [!CAUTION]
> **Commands are at your own risk.** Lock, unlock, windows, boot, climate, engine start and charging commands act on a real car. You are responsible for the commands you send and the automations you build. Check the car or the Volvo Cars app when it matters, and don't rely on this for anything safety critical.

> [!NOTE]
> **Why "Volvo C3"?** The integration uses Volvo's C3 services, the same ones the Volvo Cars app uses, not Volvo's official public API (which is not available in some countries, including Australia). Nothing in it is specific to one market, so it is named after the platform, like Polestar C3.

## Supported cars

Built and tested on an **Australian Volvo XC40 Recharge (2023)**. The integration uses Volvo's C3 platform, the same one the Volvo Cars app uses, so other Volvo cars on that platform should work, but features differ between models and not every model has been tested. The integration asks the car which features it supports and hides the rest, so a missing entity usually means the car doesn't offer it. For example, the XC40 reports no tyre pressures and no climate settings.

Petrol, diesel and plug-in hybrid cars get fuel sensors and, where the car supports it, engine remote start. Cars without a charging plug have their battery and charging entities hidden. One plug-in hybrid has been reported on so far (an S60), and no petrol or diesel car, so a report from an owner is especially welcome.

**Volvo IDs from the Americas (the US, Canada and others) aren't supported yet.** They use a separate sign-in that we can't test. If you have one and can help, see [TESTING.md](TESTING.md#help-wanted-volvo-ids-from-the-americas).

Reports of what works and what doesn't on your model are welcome. Please [open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues).

## Features

What works depends on the car, so this is listed by car platform. An entity is hidden when your car doesn't report the feature.

- ✅ Confirmed on a real car
- ◯ Expected, but no owner has confirmed it. A [car report](https://github.com/BeauGiles/ha-volvo-c3/issues/new?template=car_report.yml) turns it into ✅
- ⚠️ Reported not working
- ➖ The car doesn't have it or doesn't report it

| Platform | Tested on |
| --- | --- |
| CMA | XC40 Recharge 2023 (maintainer) |
| SPA | S60 T8 Recharge 2024 (one owner report) |
| SPA2 | No reports yet |
| SEA | No reports yet |

**SPA2 (EX90, ES90) and SEA (EX30):** no car reports yet, so they aren't in the tables. Most features are expected to work. These cars may also have tyre warnings and pressures, cold battery status, a cabin air filter rating, seat and steering wheel heating, climate timer temperature and heating, target SoC mode, battery preconditioning and controls for one climate timer. Sunroof and fuel or engine features don't apply to them.

### Read

| Feature | CMA<br>XC40, C40 | SPA<br>S60, S90, V60, XC60, XC90 |
| --- | :---: | :---: |
| **Charging and battery** | | |
| State of charge, range, charging status, time to full charge | ✅ | ✅ |
| Charging power, current, voltage | ✅ | ⚠️¹ |
| Plugged in, charger connection and type | ✅ | ✅ |
| 12V battery level (%) | ➖² | ➖² |
| Cold battery status, battery energy available | ➖ | ➖ |
| **Location and trips** | | |
| Parked location, with address | ✅ | ✅ |
| Odometer, trip meters, average consumption and speed | ✅ | ✅ |
| Driving journal (opt in) | ✅ | ✅ |
| **Body, service and software** | | |
| Doors, windows, bonnet, boot, central lock | ✅ | ✅ |
| Service and fluid warnings, light status | ✅ | ✅ |
| Tyre warning and pressures | ➖ | ➖ |
| Software version and date installed | ✅ | ✅³ |
| Last successful update | ✅ | ◯ |
| **Climate and air** | | |
| Cabin PM2.5, air purification status | ✅ | ✅ |
| Cabin air filter rating | ➖ | ➖ |
| Weather and outside air quality at the car | ✅ | ✅ |
| **Fuel and engine** | | |
| Fuel amount, level, range and consumption⁴ | ◯ | ✅ |
| Engine remote start status⁴ | ◯ | ✅ |

### Control

| Feature | CMA<br>XC40, C40 | SPA<br>S60, S90, V60, XC60, XC90 |
| --- | :---: | :---: |
| **Locks and body** | | |
| Lock, unlock, boot lock | ✅ | ✅ |
| Open and close boot (power tailgate) | ✅ | ◯⁵ |
| Flash lights and horn | ✅ | ✅ |
| Open and close all windows | ✅ | ✅ |
| Open and close the sunroof⁶ | ✅ | ✅ |
| **Climate** | | |
| Start and stop climate | ✅ | ✅⁷ |
| Choose the climate temperature⁸ | ➖ | ➖ |
| Choose seat and steering wheel heating⁸ | ➖ | ➖ |
| Start air purification | ✅ | ✅ |
| Parking climate timers: times and days (opt in)⁸ | ✅ | ◯ |
| Controls for a car with one climate timer | ➖ | ➖ |
| Choose a climate timer's temperature and heating (opt in)⁸ | ➖ | ➖ |
| **Charging** | | |
| Target SoC, charging amp limit | ✅ | ➖⁹ |
| Target SoC mode (daily, long trip, custom) | ➖ | ➖ |
| Charging schedule | ✅ | ✅ |
| Start and stop charging | ✅¹⁰ | ⚠️¹⁰ |
| Start and stop battery preconditioning for fast charging, with status | ➖ | ➖ |
| Saved charge locations | ◯ | ◯ |
| Minimum charge level, amp limit and optimised charging at each saved location | ◯ | ◯ |
| **Engine, actions and software** | | |
| Engine remote start and stop⁴ | ◯ | ✅⁷ |
| Start climate and charging schedule actions | ✅ | ✅ |
| Software update: schedule, install, cancel | ◯ | ◯ |

1. The S60 doesn't send them (owner diagnostics taken while charging). A sensor for a reading the car has never sent is hidden after about 10 minutes of charging, and comes back if one arrives.
2. The XC40 and S60 tested send no level. Other cars may.
3. The S60 sends a version but no date installed yet.
4. Petrol and plug-in hybrid cars. The XC40 tested is electric.
5. Some cars report remote boot control but have no power-closing boot, as on the S60 tested, so **Close boot** does nothing. It can't be detected, so disable that button in Home Assistant if yours is one.
6. Cars with an opening sunroof.
7. On the S60, remote start runs the engine only if the battery is low; otherwise it preconditions the cabin, for 15 minutes. Climate started while unplugged runs for only 3 minutes (owner report).
8. The XC40 always uses 22°C and turns seat and steering wheel heating on by itself when it's cold. You can't choose either, but climate and timers still work. The S60 doesn't take a temperature either.
9. The S60 answers "not supported".
10. Start charging failed on the S60. It's fixed in 0.6.6: confirmed on an XC40, not yet on an S60.

For how this compares with Polestar C3, see [Volvo C3 and Polestar C3](docs/compared-to-polestar.md).

## Entities

The [features](#features) tables list what is read and controlled. By Home Assistant platform:

| Platform | Entities |
| --- | --- |
| Sensor | Charge, range and charging; 12V battery level; climate; odometer, trips and consumption; fuel (cars with an engine); service, tyres and cabin air filter; software; location address; battery preconditioning status¹⁶; connection and last successful update; weather; vehicle info, VIN and car images; last command and last charging error |
| Binary sensor | Online, In use, Climate active, Plugged in, Charging, Charging schedule overridden, At charge location, doors, windows, sunroof, bonnet, boot, charge port or fuel filler flap, and one for each warning |
| Device tracker | Parked location: where the car was parked, read every 30 minutes and after each trip |
| Lock | Lock, Boot lock |
| Switch | Climate, Charging, Charging schedule, Air purification, Climate timer 1 to 8¹⁵, repeat weekly and days on a one-timer car¹⁵ ¹⁶, optimised and bi-directional charging per saved location¹⁶, Battery preconditioning¹⁶ |
| Number | Target SoC, Charging amp limit, Climate target temperature, Engine remote start run time, Timer target temperature¹⁵, minimum charge level and current limit per saved location¹⁶ |
| Select | Seat and steering wheel heating, Target SoC mode, timer heating and battery preconditioning¹⁵ |
| Button | Flash lights, Horn, Lights and horn, Lock with reduced alarm, Refresh, and open and close for windows, sunroof and boot, and engine remote start and stop |
| Time | Charging schedule start and end, climate timer departure time on a one-timer car¹⁵ ¹⁶ |
| Calendar | Parking climate timers, up to eight¹⁵ |
| Update | Software update |

15. With the [climate timers](#climate-timers) option on.

Entity IDs come from the model and the last 6 characters of the VIN, for example `sensor.xc40_123456_state_of_charge`. They never contain the registration plate. An entity keeps the ID it was first given, so an older install can have different ones.

**Online** says whether the car can receive commands now. **Connection** reads "Online", "In use" while the car is being driven, or "Offline: reason", with the full explanation in its attributes.

## Install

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

1. Download the source code of the [latest release](https://github.com/BeauGiles/ha-volvo-c3/releases/latest), unzip it and copy its `custom_components/volvo_au/` folder into `config/custom_components/volvo_au/`.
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
2. Enter your Volvo ID email and password (a Volvo ID from the Americas [won't work yet](TESTING.md#help-wanted-volvo-ids-from-the-americas)). The password is sent only to Volvo, and isn't saved.
3. Enter the one-time code Volvo emails you.
4. If the account has more than one car, choose which to add. To add another later, run setup again.

You'll see the same choice if Home Assistant asks you to sign in again, or if you change the account: **Settings → Devices & Services → Volvo C3**, then **⋮ → Reconfigure** next to the car. Both keep your entities and their history, as long as the account has the same car.

> [!TIP]
> **Car not listed?** Check that the owner has shared the car with this account (invited it as a key user in the Volvo Cars app), then run setup again.

### Sign in with a web browser instead

Use this if the email and password don't work, or if you'd rather not type your Volvo password into Home Assistant. You sign in on Volvo's own page in Chrome or Edge on a computer, then copy the address it ends on. Steps: [Sign in with a web browser](docs/sign-in-with-browser.md).

## Options

Open **Settings → Devices & Services → Volvo C3 → Configure**.

| Option | Default | What it does |
| --- | --- | --- |
| Idle poll interval | 600 seconds (60 to 86400) | How often data that isn't streamed is read while the car isn't active, such as charging settings, odometer and weather. |
| Active poll interval | 120 seconds (30 to 3600) | Used instead while the car is active (see below). Never slower than the idle interval. |
| Settings check interval | 30 minutes (5 to 60) | How often charge and timer settings are read while parked and unplugged (every 5 minutes while in use or plugged in). A change made in Home Assistant shows at once; one made in the Volvo app shows within this time. |
| Live updates | On | Keep streams open so changes arrive as they happen. Off polls only. |
| Driving journal | Off | Adds **Last trip**, **Trips this month** and **Distance this month**, and the `get_trips` and `get_trips_summary` actions. Off by default because trips include where you drove. The journal must also be turned on in the Volvo app. |
| Climate timers | Off | The car's parking climate timers. See [Climate timers](#climate-timers). |
| Look up address | Off | Shows the street address outside your zones, by sending the car's position to OpenStreetMap. See [Address lookup](#address-lookup). |
| Zone only location | Off | Reports only which Home Assistant zone the car is in. See [Zone only location](#zone-only-location). |
| Registration plate | Empty | Shown on the device. Volvo normally supplies it; fill it in only to override it. |

The car counts as active while charging (unless a battery stream already pushes the charge level), with the climate on, while in use, and for 5 minutes after a trip. Being unlocked, plugged in, or left with something open does not count.

### Address lookup

**Location address** shows the name of the Home Assistant zone the car is in. With **Look up address** on, it shows the street address when the car is outside every zone: the car's position is sent to [OpenStreetMap's Nominatim service](https://operations.osmfoundation.org/policies/nominatim/). With it off, the sensor shows **Away** there and nothing is sent. The location tracker, the map and zones work either way. Setups made before this option existed have it on until you turn it off.

Its `parked_since` attribute is when the car parked there, left out while it is driven.

The integration reads the car's position whatever you choose, and Volvo receives it from the car. To keep coordinates out of Home Assistant too, use [Zone only location](#zone-only-location): it overrides **Look up address**, and nothing is sent to OpenStreetMap.

### Zone only location

With this on, Home Assistant is told which zone the car is in and never where it is:

- The location tracker shows Home, the zone's name or Away, with no latitude or longitude. The car is not on the map.
- **Location address** shows the zone's name or Away. Nothing is sent to OpenStreetMap.
- Trips (the **Last trip** sensor and `get_trips`) have no places or coordinates.

It needs Home Assistant 2026.6 or newer; on an older one the tracker shows Unknown. It only changes what Home Assistant holds: Volvo still receives the car's position. History recorded before you turned it on stays until Home Assistant purges it.

### Climate timers

The option adds a switch and a calendar for each of the car's parking climate timers, a **Next climate timer** sensor and three actions to add, change and delete timers. More: [Climate timers](docs/climate-timers.md).

### How updates work

Battery, doors and locks, the car's usage mode, climate and the odometer are streamed in real time, so polling mainly covers the rest. **In use** and **Connection** follow the usage mode stream, so they change within seconds of the car being unlocked or driven. What a working stream delivers is polled only every 30 minutes, as a safety net.

More: [How updates work](docs/how-updates-work.md), with when streams reconnect and how often slow-changing data is read.

## Services

The integration adds actions for what doesn't fit a single entity. Fields are in **Developer tools → Actions**.

| Action | What it does | Target |
| --- | --- | --- |
| `volvo_au.start_climate`¹⁶ | Start the climate, with a temperature and seat and steering wheel heating on cars that take them (not the XC40). Also changes the settings of a climate that is running. | The car or any of its entities |
| `volvo_au.set_charge_timer`¹⁶ | Set the charging schedule's start, stop and on or off. Only the fields you give change. | The car or any of its entities |
| `volvo_au.clear_charge_timer`¹⁶ | Switch the charging schedule off, so the car charges whenever it's plugged in. The car keeps the times. | The car or any of its entities |
| `volvo_au.create_charge_location`¹⁶ | Save the car's current position as a charge location with its own charging settings. | The car or any of its entities |
| `volvo_au.update_charge_location`¹⁶ | Change a saved charge location. Only the fields you give change. | The car or any of its entities |
| `volvo_au.delete_charge_location`¹⁶ | Delete a saved charge location. | The car or any of its entities |
| `volvo_au.schedule_ota`¹⁶ | Install the waiting software update after a delay in minutes. | **Software update** |
| `volvo_au.cancel_ota`¹⁶ | Cancel a scheduled software update. | **Software update** |
| `volvo_au.get_trips` | List trips for a period, optionally with coordinates. | One of the integration's sensors |
| `volvo_au.get_trips_summary` | Totals for a period. | One of the integration's sensors |
| `volvo_au.set_climate_timer` | Add a timer in the car's first empty slot. | The car or any of its entities |
| `volvo_au.change_climate_timer` | Change a timer in place. Give only what changes. | A **Climate timer** switch or timer calendar |
| `volvo_au.delete_climate_timer` | Delete a timer. Later timers then [move down a slot](docs/climate-timers.md#actions). | A **Climate timer** switch |

16. Experimental.

- **Trips** need the driving journal option, and **climate timers** the climate timers option.
- **Charge locations** need one saved in the Volvo Cars app first, as the car's record doesn't say whether it supports them. The ids are in the **At charge location** sensor's `locations` attribute.

Using Claude, Gemini or Home Assistant Assist with the timers and climate: see [Using with an AI assistant](docs/ai-assistant.md), with a prompt to paste and an example script.

## Dashboard card

[Volvo Car Card](https://github.com/BeauGiles/ha-volvo-card) shows the car on a dashboard the way the app does: its own pictures in its own colour, battery and range, what's open, charging, climate, climate timers, the outside weather and the main controls. It's made for this integration (climate timers and the outside weather need 0.6.0 or later). Install it from HACS as a custom repository, category *Dashboard*.

<img src="https://raw.githubusercontent.com/BeauGiles/ha-volvo-card/main/assets/screenshot-xc40.jpg" alt="XC40 cards: charging from behind with the cable plugged in, and the overhead view with a door and the boot open" width="420">

## Notifications and Live Activities

[Example automations](docs/live-activities.md) show charging and climate as a Live Activity on iOS or a live update on Android.

## FAQ

**Which cars have been tested?**

| Car | Market | Reported by | Notes |
| --- | --- | --- | --- |
| XC40 Recharge (2023, electric) | Australia | maintainer | The CMA column in the [features](#features) tables |
| S60 T8 Recharge (2024, plug-in hybrid) | Australia | owner report ([#262](https://github.com/BeauGiles/ha-volvo-c3/issues/262)) | The SPA column in the [features](#features) tables |

Other Volvo cars on the C3 platform should work. [Open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues/new/choose) with **Car report** to add yours.

**An entity is missing, or says "Disabled by integration".**
The integration hides entities for features the car says it doesn't have, or that it never sends data for. For example, an XC40 sends no cold battery status and no tyre pressures, so those are disabled. They are disabled, not deleted, and come back by themselves if the car starts sending the data. See [Supported cars](#supported-cars).

**Does this wake the car or drain the 12V battery?**
No. Streaming and polling read what Volvo's cloud already has; the car sends updates when it chooses. Only commands (lock, climate, charging and so on) reach the car itself.

**How can I tell AC from DC charging?**
The **Charging type** sensor reads None, AC, DC or Wireless. **Charger power status** says whether the charger is supplying power.

**Can I use this alongside the official Volvo integration?**
Yes. They use different domains (`volvo` and `volvo_au`), so both can be set up at once. The official one only works where Volvo's public API is offered (see the warning at the top), and should be your first choice there.

**Why is the domain `volvo_au`?**
The integration started as an Australian-market project. Nothing in it is specific to Australia any more, but the domain stays, because changing it would change every entity ID.

**A command failed.**
Volvo refuses a command in some situations, for example when the car is offline, being driven, or already busy. The error in Home Assistant says which, where Volvo tells us. Try again in a few minutes.

**I can't sign in.**
If Home Assistant says Volvo refused the sign-in, or that it didn't go as expected, [sign in with a web browser](#sign-in-with-a-web-browser-instead) instead. If Volvo's page says "We're sorry! An error has occurred" after the one-time code, close the tab and start again from a new link. If it keeps happening, [open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues) with the error, but leave out your password, the one-time code and anything after `code=`.

**Something stopped working.**
Download diagnostics from **Settings → Devices & Services → Volvo C3 → ⋮ → Download diagnostics**, straight after the problem if you can, and attach it to an issue. More: [Diagnostics](docs/diagnostics.md), with what it contains and what it leaves out.

## For developers

The code that speaks to Volvo's servers is in `custom_components/volvo_au/volvo_api.py`. [Backends and services](docs/backends.md) lists what it calls. Run the tests with `uv run --with pytest --with voluptuous --with python-dateutil pytest -q`.

Planned work is in the [open issues](https://github.com/BeauGiles/ha-volvo-c3/issues), and what still needs trying on a car is in [TESTING.md](TESTING.md). There is also a [proposal](docs/design-shared-c3-library.md) for sharing the server code with Polestar C3.

## Credits

This started as a fork of [seiken27/ha-volvo-au](https://github.com/seiken27/ha-volvo-au) (MIT), which worked out the Volvo ID sign-in and the C3 services for Australian Volvo EVs, and has since been reworked. [Compared to upstream](docs/compared-to-upstream.md) lists what's different. Thanks to its author, and to:

- [volvo2mqtt](https://github.com/Dielee/volvo2mqtt) (MIT) by Linus Dietz and contributors. The email and password sign-in is adapted from its sign-in code, written by Barry Jarman.
- [John White](https://github.com/johnpwhite), for the window, boot and charging commands, the Online sensor and clear errors when a command fails.
- [ericyew](https://github.com/ericyew/unofficial-polestar-api) (MIT), for what the replies to charging commands mean, and a fix for live updates.
- [Hisingen](https://github.com/NicolasKheirallah/Hisingen) (MIT), for the units of the battery energy sensors.
- [hugo-nz](https://github.com/hugo-nz), for the 12V battery level.
- Everyone who has reported an issue or tested on their own car.

See the [changelog](CHANGELOG.md) for what changed.

## ☕ Support

If this saved you some time and you'd like to support me, you can leave a tip at [b3.au/tip-jar](https://b3.au/tip-jar).

## License

MIT: see [LICENSE](./LICENSE). The sign-in code adapted from volvo2mqtt keeps its own MIT notice, in [signin.py](custom_components/volvo_au/signin.py).

## Disclaimer

This project is independent. It is not affiliated with, authorised by, endorsed by or supported by Volvo Cars or any of its subsidiaries. "Volvo" and related names and logos are trademarks of their owners and are used only to say which cars this works with.

- **Terms of service.** Using it may breach the Volvo Cars terms of service in some regions, and could lead to your account being limited or blocked. Consider using a secondary account that has been given access to your car.
- **It controls a real car.** You are responsible for the commands you send and the automations you build. Do not rely on this for anything safety critical.
- **Your credentials.** Sign-in tokens are stored in your Home Assistant configuration. Protect your backups and access accordingly.
- **No warranty.** Use it at your own risk. It is provided as is, as set out in the licence. The authors are not responsible for any consequences of using it, including vehicle malfunctions, warranty implications or account restrictions. **Please do not contact Volvo Cars or your dealer for help with this integration**; open an issue here instead.
