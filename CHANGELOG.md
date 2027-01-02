# Changelog

All notable changes to Volvo C3 (domain `volvo_au`). This integration and [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3) talk to the same Volvo C3 backend and were brought in line with each other on 18 and 19 November 2026, so most entries here have a matching entry in the Polestar changelog.

Dates are 2026.

## Unreleased

Updating needs nothing: no entity IDs change.

### Changed

- On a car that never sends **Charging power**, **Charging current** or **Charging voltage** (such as an S60 plug-in hybrid), that sensor is now hidden after about 10 minutes of charging without it. It comes back if a reading ever arrives, and one you unhide yourself stays unhidden.

## 0.6.6b7 (2 January)

Updating needs nothing: no entity IDs change.

### Added

- On a car with one climate timer (such as a Polestar 4), with the **Climate timers** option on: a **Climate timer departure time** entity, a **Climate timer repeat weekly** switch and a switch for each day, as in the app. Experimental: no one-timer car has been seen yet. ([#206](https://github.com/BeauGiles/ha-volvo-c3/issues/206))
- Entities for each saved charge location: **minimum charge level**, **current limit**, **optimised charging**, and **bi-directional charging** on a car that says it can feed power back. Cars that say a setting isn't supported don't get it. A location renamed later keeps its old entity names until Home Assistant restarts. Experimental: not yet tried on a car with a saved location. ([#169](https://github.com/BeauGiles/ha-volvo-c3/issues/169))
- **Battery preconditioning** switch and status sensor, to get the battery ready for fast charging, on a car that says it has manual preconditioning. Experimental: not tried on a car. ([#153](https://github.com/BeauGiles/ha-volvo-c3/issues/153))

### Fixed

- **Start charging** and **Stop charging** (the **Charging** switch) now send the request the way the Volvo app does. They sent the VIN on its own, which could make them fail, for example with "Service unavailable". Not yet confirmed on a car.

## 0.6.6b6 (1 January)

Updating needs nothing: no entity IDs change.

### Fixed

- Turning the climate off a moment after turning it on now stops it. The stop could be skipped while the start was still being sent, leaving the climate running.
- Turning the climate off and straight back on now leaves it on, even when the car answers the off last.
- The **Climate** switch keeps showing what you chose while the car catches up (up to about 2 minutes), instead of the old state.

## 0.6.6b5 (1 January)

Updating needs nothing: no entity IDs change.

### Added

- **Last successful update** sensor (diagnostic): when a poll last got an answer. It moves on even when nothing changed, and stays readable while polls fail. Off by default, as it changes on every poll: enable it on the car's device page.
- **12V battery level** sensor (diagnostic, %) for cars that send a charge level. It is hidden on cars that don't. Experimental: the field comes from community testing, with thanks to [hugo-nz](https://github.com/hugo-nz).

### Changed

- Charging current's `phases` attribute comes from the battery reply when it names it, without the extra request.
- A reading the car answers "not supported" (for example Target SoC and Charge current limit on an S60) is asked for once, then once a day, instead of on every update.
- Warning sensors (Washer fluid, Brake fluid, Service required, Tyre warning and Light status) keep their own icon while on, instead of a generic alert circle. **Engine coolant low**, **Oil level low** and **Alarm triggered** have their own icons.

## 0.6.6b4 (29 December)

Updating needs nothing: no entity IDs change.

### Added

- **Location address** has a `parked_since` attribute: when the car parked there. It is left out while the car is driven. The car card shows it as "Parked since".

## 0.6.6b3 (29 December)

Updating needs nothing: the address lookup stays on for existing setups.

### Added

- **Look up address** option, off for new setups: whether the car's position is sent to OpenStreetMap to show its street address. With it off, **Location address** shows the zone's name or Away. Existing setups keep the lookup on.

## 0.6.6b2 (28 December)

### Changed

- **Location** is now **Parked location**, which is what it always was: the spot where the car last parked. An entity ID ending `_location` changes to end `_parked_location`, keeping its history. **Update dashboards, automations and scripts that use the old ID.** With the Volvo Car Card, use 1.4.1 or newer.

### Added

- The diagnostics download says whether your car answers with a live position (`extra_reads.live_location`): if it does, how old the reading is and how far it is from the parked spot, never the position itself. To help, download diagnostics while the car is being driven (with someone else at the wheel) and attach it to an issue.

## 0.6.6b1 (28 December)

Updating needs nothing: no entity IDs change.

### Added

- **Zone only location** option, off by default: Home Assistant is told which zone the car is in and never where it is. Location trackers have no latitude or longitude, **Location address** shows the zone's name or Away with no address lookup, and the **Last trip** sensor and `get_trips` leave out places and coordinates. Needs Home Assistant 2026.6 or newer. See the README.

## 0.6.5 (26 December)

Everything since 0.6.4, gathered from the 0.6.5 betas. Updating needs nothing: no entity IDs change.

### Added

- **Charging** diagnostic binary sensor, on while the car is charging. Home Assistant uses it to show the car's battery icon as charging, for example at the top of the device page, which a switch can't do. The **Charging** switch stays as it is.
- **Charging current** has a `phases` attribute: 1 or 3 while charging on AC, otherwise empty. The current is per phase, so 6 A is about 1.4 kW on one phase and 4.3 kW on three. It takes one extra request each time charging starts. Confirmed on an XC40 (2023) against the charger's own reading of each phase. On another model, please say if it is empty or doesn't match your charger (see [TESTING.md](TESTING.md)).
- **Target SoC** has a `pending_target` attribute while the car hasn't confirmed a new target yet. It is left out the rest of the time. Not seen on a real car yet.
- The diagnostics download includes the last command sent from Home Assistant (`last_command`): what it was, how Volvo answered and when.
- `streams` in the diagnostics includes the charging error listener (`charging_error`): how often it has connected, how long the last connection lasted and when an error last arrived.
- Poll interval changes in the event history say whether the car is `active` or `idle`.
- The diagnostics download includes the battery's raw fields (`battery_grpc`), with those the normal reading leaves out.
- **`create_charge_location`, `update_charge_location` and `delete_charge_location` actions** (#165), experimental: save the car's current position as a charge location with its own name, current limit, minimum charge level and optimised charging, change any of those, or delete it. Update and delete take the location's id, now listed in the **At charge location** sensor's `locations` attribute, and refuse an id the car doesn't have, so a typo can't change or delete another location.
- The charge location actions are refused until the car has a saved charge location: save the first one in the Volvo Cars app. The car record doesn't say whether a car supports charge locations, so a saved one is the only sure sign.

### Changed

- **Climate** started from the Volvo Cars app or by a timer shows sooner. While parked, the climate stream now reconnects after 1 minute instead of 5. This is about 275 more requests a day.
- **Charger connection** and **Charging status** show sooner after plugging in a parked car. The battery stream now reconnects after 30 seconds instead of 5 minutes while parked, as plugging in doesn't show on the doors and locks stream. This is about 370 more requests a day.
- Commands are sent while the car is in power saving mode, or when Volvo gives no reason for it being unavailable. They used to be refused, although the car wakes for them.
- **Connection** says why the car is offline while a software update installs (`Offline: updating`), during stolen vehicle tracking (`Offline: tracking`) and in service mode (`Offline: service mode`). Commands are still refused then.
- Fewer requests while plugged in: charging errors are listened for during the 5 minutes after plugging in and after a command from Home Assistant, not the whole time the car is plugged in. **Last charging error** may miss an error from a change made in the app later in a charge.
- The climate [Live Activity](docs/live-activities.md) example shows what the car is doing and the target temperature (`Cooling to 22°C`, or `Cool 22°C` in its short text) with a flame, snowflake or fan to match, and refreshes when that changes. It says "Starting climate" until the car reports what it is doing, and no longer shows what started the climate.
- The documents are shorter and up to date. [Backends and services](docs/backends.md) now lists the services the integration calls.
- A read that gets no answer is given up on after 30 seconds and keeps its last value. It could hold up an update for 5 minutes.
- A door, window, sunroof, bonnet or boot left open no longer counts as the car being active, so a parked car keeps its slower updates. On 21 December a window left open for 2 hours kept every stream reconnecting every 2 minutes, about twice the usual number of connections. Opening or closing something still shows as before, and keeps the streams quick for 3 minutes.
- While parked, the odometer and air purification streams reconnect after 15 minutes instead of 5. A trip ending or climate starting still wakes them at once.
- A door or lock change keeps the streams quick for 3 minutes instead of 5.
- The parked location is read every 30 minutes, instead of every 15 while parked and on every poll while in use. During a drive it is still the previous spot. It is still read 1 and 3 minutes after a trip.
- **Time to charge for trip** and **Time to minimum SoC** show as unknown instead of 0 when the car gives no time, which is whenever no trip needs a charge or no minimum SoC applies.
- The diagnostics download keeps the car's visual id and its picture links whole.
- The diagnostics event history leaves out routine stream reconnects, which happen every 2 minutes or so and filled most of its 5,000 lines, so it covers a full day. The first connection, early closes, failures and recoveries are still listed.
- The event history also shows when a field nobody has mapped yet appears, changes or goes away.
- When the car reports driving for under a minute, it counts as a trip only once the odometer has moved. Getting in or opening a door can report driving for a few seconds, and each time set off 5 minutes of quick updates and two reads of the parked location.
- `sections_without_data` in diagnostics leaves out the sections the car doesn't support, which are already in `unsupported_fetches`, so it lists only what the car supports but hasn't given yet (#204).
- The README says that **Location** is where the car was parked, polled rather than streamed (#207).
- `wakes` in the diagnostics counts only what cut a stream's wait short, and no longer every reading during a drive.

### Fixed

- Signing in with an email and password works again. Volvo now asks "Choose where to sign in" first, which stopped the sign-in with an unexpected page error. "All other countries" is chosen for you; a Volvo ID made in the Americas isn't supported.
- Home Assistant asks you to sign in again when your Volvo sign-in ends. It never did: the entities just stopped updating or became unknown.
- Home Assistant no longer uses a full processor core for minutes at a time while the car is unplugged and in use or just parked, mostly in the 5 minutes after a trip. The charging error listener was checking over and over instead of waiting. This began on 29 November.
- Climate starts and stops the car ignores are followed up. A start the car takes but never acts on is sent once more, 20 seconds later, including one sent just after a stop. If the climate still hasn't started after another 100 seconds, **Last command** shows `failed` with the reason and any error the car reports. It used to stay on `sent` or `success` with the climate off. Stopping the climate cancels the second try, and a stop sent while the climate is starting is sent again once it runs, so turning it off a few seconds after turning it on no longer leaves it running.
- A command that undoes the one just sent is no longer dropped. Unlocking within a few seconds of locking (or the reverse), or starting the climate or charging just after stopping it, was skipped because the car's last reading still showed the old state.
- **Charging status** changes from `charging` to `idle` 15 seconds after charging stops, as intended. Home Assistant rejected that update and logged a thread error, so the sensor kept showing `charging` until the car's next update. This began on 30 November.
- A climate timer that runs once shows off within seconds of its climate ending. If a poll came in at the same moment, it could stay on until the next one, about 10 minutes later.
- **Next climate timer** no longer jumps a week ahead when a timer that runs once has just run and the car hasn't switched it off yet. It showed that date until the timers were next read. The timer's calendar did the same.
- After a command, the car is read again until it reports a change, up to about two minutes. Only the first read, about 3 seconds after the command, was made, so a slower change could show late.
- A charging schedule change that Volvo refuses shows an error. It read as sent.
- Diagnostics no longer include the names and IDs of saved charge locations.
- A calendar event with an end date is refused with the reason, whatever way the date is written. Most gave an unknown error.
- Losing the connection just after signing in shows "Couldn't reach Volvo" instead of an unknown error.
- A software update command that can't reach Volvo shows a readable error.
- The example Live Activity automations and the AI assistant guide use the entity IDs a new install gets.
- Starting Home Assistant while Volvo or your internet connection is down retries the setup until it works. It used to start with every reading unknown until a later poll.
- If only the list of what your car has can't be read at startup, it is tried again at every poll, and the integration reloads once it has it. It used to wait a day.
- Changing two parts of the charging schedule quickly, such as the start and then the stop time, keeps both. The second change used to send the old value of the first one again. The same goes for the climate timer settings (temperature, seat and steering wheel heating, battery preconditioning).
- A live stream that drops retries after 30 seconds, as intended, rather than 60.
- The device page shows the installed software version. It showed the one an update offers.
- A hybrid without a charging plug stays that way when its details are read again each day. Its charging data was read again from then on.
- Charging to the minimum level shows as charging.
- Smart charging shows as charging, in **Charging**, the charging switch and how often updates are read. Paused smart charging still doesn't. Not seen on a real car yet.
- A climate timer that runs once shows on its calendar only on the day it runs. It used to appear in every week.
- An update that is downloaded or scheduled can be installed from Home Assistant, which refused because it counted as already in progress.
- The climate Live Activity example shows "Climate finished" after a run shorter than 28 minutes, such as one from a timer. It took any short run as stopped early and cleared the activity. It now counts down to the time the car says the climate ends.
- The 5 minute refresh in the climate Live Activity example no longer runs while the climate is off. If it landed just as the climate stopped, it could cut off the "Climate finished" message or leave the activity showing.
- Changing the charging schedule before it has been read from the car is refused. It used to send midnight for the times it didn't know, replacing the car's own. The Set charging schedule action still works then if you give both times.
- The charging schedule isn't sent while the car is offline or in use. The other commands already checked.
- A failed read keeps the last value, with live updates off too, instead of making the entities unknown until the next good read. The log says once when a read starts failing and once when it recovers.
- Doors, windows and other openings the car doesn't report show unknown, not closed.
- **Address** is looked up at most once a minute, including when a lookup fails. While the address service was refusing requests it was asked again at every update.
- The charging error listener waits out the whole pause after "too many requests", instead of retrying after 30 seconds.
- **Charger power status** shows **Available but inactive**, instead of unknown, just after plugging in. Volvo calls it "power available but not activated".
- The event history records every door, window and lock change in a reading. When several came at once, only the first was recorded, so a door could close without having opened.
- Logs name the car by the last 6 characters of its VIN, as its device name does, instead of the whole VIN.
- Diagnostics no longer hide the names of pollutants and pollen types.
- **Charging power**, **Charging current** and **Charging voltage** show as unknown, instead of 0, on a car that is charging but never reports them. Cars that do report them still show 0 while charging is paused or stopped, so their history has no gaps.
- While the car charges, only the battery, charging error and climate streams stay live. Each battery update also woke the usage mode, air purification, odometer and doors and locks streams, so they reconnected every 2 minutes instead of waiting as they do while parked. This saves about 70 requests per hour of charging. Plugging in, unlocking, driving, climate and commands still wake them.

## 0.6.4 (18 December)

Everything since 0.6.3, gathered from the 0.6.4 betas. Updating needs nothing: no entity IDs change. The new actions and climate timer settings are experimental: the XC40 can try the charging schedule actions, but none of the climate settings, so reports from owners of cars that have them are welcome.

### Added

- **Cabin air filter** sensor (excellent, good, moderate or poor) and a **Cabin air filter replacement** problem sensor that turns on at moderate or poor, when the app says to replace the filter. They are hidden on cars that don't rate their filter, such as the XC40 tested here, and appear after a restart if the car starts to.
- **Software installed** diagnostic sensor: when the car's current software was installed. It was already the `installed_at` attribute of **Software update**; it is now a sensor of its own. Unknown on a car that hasn't had an over-the-air update yet.
- **Vehicle info** now shows the car's charging inlet (`charging_inlet_type`, for example `ccs_type_2` on an Australian XC40) and whether it charges on AC and on DC (`charging_supports_ac_charging`, `charging_supports_dc_charging`). Read from the car record every 6 hours.
- **`start_climate` action** with temperature and seat and steering wheel heating, for cars that take them when the climate is started remotely (#163). Anything left out uses the car's climate settings in Home Assistant, and a setting the car's record says it doesn't take is refused with a message rather than dropped.
- **`set_charge_timer` and `clear_charge_timer` actions**: set the charging schedule's start, stop and on or off in one call, or switch it off (#164). They send the same message as the **Charging schedule** switch and times.
- **Climate timer settings**: **Timer target temperature**, timer seat and steering wheel heating and **Timer battery preconditioning**, read from and saved to the car (#156). Only with the climate timers option on, and only on cars whose record says they have timer settings. The XC40 says no, so they don't appear on it.
- The diagnostics download now has an **event history**: the last 24 hours of what the integration did, at most 5,000 lines. It covers each stream connecting, closing, going quiet or failing, pushed changes, a door, lock or window waking the other streams, the car's usage mode as it changes, the end of a trip, polls skipped after "too many requests", and poll interval changes. A download right after something goes wrong shows what led up to it, with no need to turn on debug logging first. It holds no VIN, position or other identifiers, and starts empty after a restart or reload. The same lines go to the debug log when debug logging is on.
- Diagnostics also list the **hidden sections** (the ones the car had no data for on the first poll, whose entities are hidden) and what the car doesn't support: `unsupported_fetches`, `unsupported_streams` (streams sent as a one-off snapshot) and `unsupported_commands` (features the car's record turns off, leaving out any turned off in the options).

### Changed

- **Vehicle info** is now on by default, since it holds much of what the car reports about itself. Where the integration had it turned off, updating turns it on; if you turned it off yourself, it stays off. Its attributes are still kept out of the history database.
- **Average consumption** shows as unknown, with a `volvo_reports_wrong_value` attribute, while Volvo's car record flags that car's average electric consumption as wrong. The app shows "Average electric consumption unavailable" in the same case.
- When setup finds no cars, it now says to check that the car has been shared with the account. The message for signing in to an account without this car no longer says only the owner's account will do.

## 0.6.3 (7 December)

### Fixed

- The sign-in code adapted from [volvo2mqtt](https://github.com/Dielee/volvo2mqtt) now carries its MIT licence notice, which 0.6.2 left out. Nothing changes in how the integration works.

## 0.6.2 (7 December)

**You can now sign in to Volvo right in Home Assistant.** No more copying an address out of your browser's developer tools. Updating needs nothing: you stay signed in, and no entity IDs change.

### Added

- **Sign in with email and password**: enter your Volvo ID email and password, then the one-time code Volvo emails you. It works for setup, for signing in again and for **Reconfigure**. Your password is sent only to Volvo, and isn't saved. Thanks to [volvo2mqtt](https://github.com/Dielee/volvo2mqtt), which worked out Volvo's new sign-in pages.

### Changed

- Signing in with a web browser is now the second choice, in case the new way doesn't work for you. The README has [both sets of steps](https://github.com/BeauGiles/ha-volvo-c3#sign-in).

## 0.6.1 (6 December)

Everything since 0.6.0, gathered from the 0.6.1 betas. Updating needs nothing: no entity IDs change.

### Added

- **Battery energy available**, **Battery energy gain when warm** and **Battery discharge power limit** sensors, from the battery's discharge info: how much energy a cold battery can give now, how much more it will once it has warmed up, and its power limit. They are hidden on cars that don't send it (the Polestar 2 and XC40 tested here don't), and come back by themselves if the car starts sending it. Thanks to [Hisingen](https://github.com/NicolasKheirallah/Hisingen) for the units.

### Changed

- The integration now looks up which C3 host your account belongs to, as Polestar C3 and the Volvo Cars app do, instead of always using the one it has built in. It asks once each time it starts, and keeps the built-in host if the lookup fails. For Australian accounts the lookup gives the same host as before, so nothing changes there. It may help cars in other countries. Diagnostics show the answer and the host in use (`c3_discovery.using`).
- The same command is no longer sent twice in quick succession. While a command is on its way, or for 10 seconds after it worked, sending it again (a double tap, or an automation that fires twice) does nothing, unless another command was sent in between. A command that failed can be sent again at once. Settings count as the same command only with the same value.
- **Lock**, **Boot lock**, **Climate** and **Charging** send nothing when the car already reports the state asked for: lock when locked, unlock when unlocked, climate on while it is starting or running, climate off while it is off (unless it was started from Home Assistant in the last minute), start charging while charging, stop charging while unplugged. When the car's state isn't known, the command is sent as before. Each skipped command is logged at info level.
- The **12V battery** problem sensor is now called **12V battery status**, so it reads OK when the battery is fine. Existing entity IDs stay the same.

### Fixed

- **Location** no longer gets a new last changed time on every update while the car stays put. Triggers and conditions with `for:` on it now hold, and a parked car no longer adds a history row on every update. It still updates when the position or zone changes.

## 0.6.0 (6 December)

Everything since 0.5.15, gathered from the 0.5.16 and 0.6.0 betas.

### Upgrading from 0.5.15

- Parking climate timers are now behind the **Climate timers** option (Configure, off by default), like the driving journal. If you had a timer calendar enabled, the option is turned on for you, so nothing disappears. With the option off the timers aren't read at all.
- Empty timer slots are hidden instead of disabled. Home Assistant reloads the integration once after updating to do this. Slots you disabled or hid yourself are left alone.
- The climate, air purification and charging schedule switches, the charging schedule times, and the amp limit and target SoC numbers raise an error when Volvo refuses the command, as the buttons and locks already did. An automation that used to carry on after a refused command now stops there.
- Cars without a charging plug (petrol, diesel, mild hybrid) lose their battery and charging entities. They are disabled, not deleted, and come back by themselves if the car's record changes. Electric cars and plug-in hybrids are unaffected.
- The Climate switch's attributes changed. `ventilation` is gone (`action` covers it). `start_reason` uses the Climate request type values (`timer`, `now_from_remote`, `now_from_hmi`, `keep_climate`) instead of `START_REASON_TIMER` and so on. `action`, `start_reason` and the new `target_temperature`, `started_at` and `ends_at` describe the running climate only, and are left out while it is off. `action` is `heating`, `cooling` or `ventilating` (`not_required` became `ventilating`). Automations that read these attributes need updating.
- **Climate running status** shows Not running (`idle`) while the climate is off, and Unknown (`undefined`) only when the car doesn't say.
- Entity IDs don't change, and nothing else needs doing.

### Added

- **Outside air quality and pollen** at the car's location, as the app's air quality card shows them, read hourly. They are attributes of the **Weather condition** sensor: `air_quality` (good, moderate or poor), `air_quality_index` (only where the provider gives one; Australia doesn't), `air_quality_time`, each pollutant's concentration (`pm25`, `pm10`, `no2`, `o3`, `co`, `so2`) with `<pollutant>_level`, `pollutant_unit`, and `pollen_<type>` (none to very high). What's there varies by country and season. Where it isn't offered, it's asked again once a day or with the Refresh button.
- **Weather condition** sensor: cloudy, partly cloudy, sunny, rainy or snowy, from the weather report the outside temperature comes from (it used to be an attribute of Outside temperature). The icon follows the weather.
- **Climate timers** (with the option on):
  - A **Climate timer** switch per slot turns a timer on or off without deleting it, as the app's timer list does. Attributes give the ready time, days, repeat and `sync_status` (`synced`, or `pending` until the car has the change).
  - Switches and calendars are named after their timer, as the app lists them (**Climate 07:00 Mon–Fri**, **Climate 16:00 Sun (once)**) and follow it when it changes. Entity IDs stay `climate_timer_1`, `parking_climate_timer_1` and so on.
  - **Next climate timer** sensor: when a switched-on timer next has the car ready, with that timer's details.
  - `set_climate_timer` adds a new timer in the car's first empty slot: target the car, or any of its entities. It can set a one-off timer on several days (it runs once, on the next of them), which a calendar event can't. When all slots are in use it says so.
  - `change_climate_timer` changes a timer in place (target its switch or calendar), only the fields given: ready time, days, repeat, on or off.
  - `delete_climate_timer` deletes the timer of a Climate timer switch. Volvo then moves the later timers down a slot, so an automation that names a timer switch by entity ID can end up pointing at a different timer.
- **Last command** sensor (diagnostic): how Volvo answered the last command sent from Home Assistant: Sent, or Failed with the reason ("privacy mode is on in the car", "another command is still in progress" and so on). Done and Delivered show only when Volvo's reply says so. Climate timer changes are included. Commands from the Volvo Cars app don't show here.
- **Car images** sensor (diagnostic): every picture Volvo has of the car as built, as attributes (`exterior_studio_side_left`, `interior_studio_driver`, the app's top-view layers, `paint_colour` and so on, with `exterior_back`, `exterior_front`, `exterior_side_left` and `exterior_side_right` for Lovelace car cards). One request a day, kept out of the recorder.
- **Climate action** sensor: Off, Heating, Cooling or Ventilating, so History and the logbook show what the climate did. It is also the Climate switch's `action` attribute.
- Climate switch attributes `target_temperature`, `started_at` and `ends_at` while the climate runs, and `errors` and `warnings` while the car reports them: why it refused or stopped the climate (`battery_low`, `not_connected_to_power`, `reached_max_runtime` and so on) and what it warns about (`battery_low`, `run_time_nearing_limit`).
- [Using with an AI assistant](docs/ai-assistant.md): which entities to read, which actions to call, what `sync_status` and Last command mean, a prompt to paste into Claude, Gemini or Assist, and an example script for Assist.

### Changed

- **Climate running status** is a diagnostic entity, next to Climate request type. The Climate switch, Climate active and Climate action show the same thing on the device page.
- Up to eight climate timer slots (as many as the car allows; the XC40 allows eight) instead of three. Timer switches and calendars are under **Configuration** on the device page. A car that says it has no weekday timers gets no timer entities and isn't asked for its timers. Setting a timer the car can't hold is refused before anything is sent.
- The Climate timers option says what the XC40 does: timers have no temperature or seat heating settings; it uses 22°C and turns seat and steering wheel heating on by itself when it's cold outside.
- Fewer requests: the 10 minute poll no longer re-reads the battery, odometer, doors and locks, availability, climate and air purification while their live stream has delivered in the last 10 minutes (about 900 fewer requests a day while parked on the XC40).
- The Charging status sensor waits 15 seconds before showing a drop from charging to idle while the car is still plugged in, so the car's brief mid-charge "idle" reports no longer flicker dashboards or set off automations. Unplugging, done and every other change still show at once.
- Live updates is no longer called experimental.
- The diagnostics download shows how polling is going: how many polls have run, how long ago each section was last read by a poll, and which sections and fields the car answered with nothing (so their entities are hidden). That is the first thing to check when a sensor shows unknown.
- **Light status** no longer lists the lights a car leaves unspecified (the attribute used to read `unknown`), so a car only shows the lights it reports.

### Fixed

- A climate running with the car's ventilation at neutral (fans only) showed no `action`. It shows `ventilating`.
- When a climate a one-off timer started ends, the timers are read again, so the timer shows switched off at once instead of up to 30 minutes later.
- The charging schedule shows a change the car hasn't confirmed yet, as the app does. A change made while the car was asleep showed the old time until the car woke, and changing the other end of the window in that time sent the old time back. Its switch's `sync_status` says `syncing` until the car has it.
- Slow reads come as often as they should. Hourly reads (air quality and pollen, software) came every 70 minutes and 30 minute reads (charge and timer settings) every 40, because each slipped one poll. No extra requests.
- Stopping the climate a few seconds after starting it no longer leaves it running: the stop is sent once more if the car starts anyway.
- Diagnostics name REST requests by their path under `api_calls` (the air quality read as `air-quality/current-conditions`, the car record as `car-information/car`), instead of `{vin}` and `car`.

## 0.5.15 (29 November)

### Fixed

- While parked, the streams now really wait 5 minutes between connections. Volvo gives every message a new random id, and the doors and locks lookout compared it, so each lookout reconnect (every 2½ minutes) looked like someone at the car and kept every stream reconnecting every 2 minutes, around the clock. The id is now ignored, as timestamps already were. On the test car the battery, odometer, climate and air purification streams went from a connection every 2 minutes to one every 7 (2 minutes open plus the 5 minute wait), which should more than halve the requests made while parked.
- Diagnostics count each stream's pushed updates exactly (lines after the first of a connection). They were worked out as lines minus connections, which undercounted, often to 0, whenever a connection ended without sending anything, such as a quiet timeout while parked.

### Added

- Diagnostics show why the streams reconnect when they do (`stream_pacing`): whether they are reconnecting at once right now and why (a trip ended, a command, a door or lock change and which one, or the car being active and how), how many reconnects followed each reason, how many waited the full 5 minutes while parked, and what cut a parked wait short.

## 0.5.14 (29 November)

### Changed

- Saved poll intervals equal to the old defaults (300 and 60 seconds) are moved to the new ones (600 and 120) once, when this version starts. The options screen saves every field, so an untouched form would otherwise have kept the old defaults. Other values are kept, and choosing 300 and 60 again later is not undone.
- While the car is driven, the odometer, climate and air purification streams wait instead of reconnecting every 2 minutes, and reconnect the moment the trip ends (their first reading is the current state). Four days of history on an XC40 and a Polestar 2 showed these change only at the start or end of a trip. About 90 fewer requests an hour while driving. On a long drive they are still read every 30 minutes as a safety net. Battery, doors and locks, and usage mode keep reconnecting at once.
- Diagnostics show whether the charging error stream is listening and why (`charging_error_listener`).
- The charging error stream is only open while the car is plugged in, or for 5 minutes after a command from Home Assistant (two or three connections). Volvo sends an error only at the moment a charging or timer change fails and keeps no error state, so it can't be polled, but listening all the time cost a reconnect every few minutes while parked and unplugged. Errors from changes made in the Volvo app while unplugged are no longer caught here; the app shows those itself.

### Added

- **Settings check interval** option (minutes, default 30, between 5 and 60): how often the charge and timer settings are read while the car is parked and unplugged. They are still read every 5 minutes while the car is in use or plugged in.

### Fixed

- The new parked location could take up to 15 minutes to show after a trip (since 0.5.13). Locking the car ended the after-trip window early, and the spot read during the drive was kept. The parked location is now dropped when a trip ends and re-read 1 and 3 minutes after parking, locked or not.

### Changed

- After a trip, the doors and locks are no longer re-read every 10 seconds: the doors and locks stream already shows the lock. The car counts as active for the full 5 minutes after a trip even once locked.
- New default poll intervals: idle 600 seconds (was 300) and active 120 (was 60). Live updates bring most changes as they happen, so polling only fills in the rest. A value you saved in the options is kept; set 600 and 120 there to use the new defaults. The active interval's minimum is now 30 seconds (was 10).
- The options screen is reworded and no longer mentions Polestar. It also no longer says an unlocked car counts as active, which is no longer the case.
- Charge and timer settings (target charge level, amp limit, charge timer, climate timers) are read every 30 minutes while the car is parked, unplugged and quiet, instead of every 5. While the car is in use or plugged in (charging or not) they are still read every 5 minutes, and a change made from Home Assistant still shows at once. About 950 fewer requests a day while parked.
- Health (service due, warning lights) is read every 5 minutes while the car is in use instead of every poll. On a 29 November drive it was a quarter of all requests. Still every 15 minutes while parked.
- Only the doors and locks stream is the lookout while parked. Usage mode waits 5 minutes between reconnects like the other streams: getting in unlocks the car first, which the lookout already catches. About 370 fewer requests a day while parked.

## 0.5.13 (29 November)

### Changed

- The parked location is no longer streamed. It pushed twice in a day of driving and parking, while keeping the stream open cost 200 to 700 requests a day in reconnects. It is read every poll while the car is in use and for 5 minutes after a trip, and every 15 minutes while parked. *Correction:* this said a new parking spot would still show within about a minute. That was not true when the car was locked quickly after parking: it could take up to 15 minutes. Fixed in 0.5.14.

## 0.5.12 (29 November)

### Fixed

- A parked car swapping between Inactive and Abandoned no longer counts as someone at the car. On a hot afternoon an XC40 swapped about 30 times an hour after parking, and each swap kept every stream reconnecting every 2 minutes (about 8,700 requests a day). Both modes mean parked, so streams now keep the 5 minute wait. Getting in, a door, a lock or the alarm still wakes them at once.

## 0.5.11 (29 November)

### Changed

- While parked, the doors and locks stream and the usage mode stream still reconnect 30 seconds after Volvo closes them, so a door, lock, unlock, the alarm or someone getting in shows within about 30 seconds instead of up to 5 minutes. A change on either keeps every stream live for 5 minutes and reconnects the waiting ones at once. The other streams keep the 5 minute wait while parked.
- While the car is in use, charging or running the climate, a stream Volvo closes normally is reconnected at once instead of after 30 seconds, so nothing is missed in the gap. The 30 second pause remains after a failed connection.

## 0.5.10 (29 November)

### Changed

- Volvo ends each live update connection after about 2 minutes, and every reconnect is a request: about 6,000 a day across the streams (29 November diagnostics). While the car is parked and nothing is happening, a closed stream now waits 5 minutes before reconnecting. Nothing is lost: the first reading of the new connection is the current state. A command, the car waking up, charging, an open door or the climate running reconnects at once, as before. About 70% fewer stream requests while parked.
- Diagnostics show how long each stream's last connection stayed open (`last_connection_s`).

## 0.5.9 (29 November)

### Fixed

- A live update stream now counts as reliable only once Volvo has actually pushed an update on it. In 0.5.8 a connection that merely stayed open for 2 minutes also counted, so the poll could stop reading the locks and charge level (to every 30 minutes) for a stream that never delivers. Diagnostics show `pushes_updates` per stream.

### Changed

- The charge now override state is read on every poll only while a charger is connected, and hourly otherwise (it only matters when a charge timer can be overridden).
- The remote data sharing setting is read once a day instead of hourly.

## 0.5.8 (29 November)

### Changed

- After a command, only what it changes is re-read (for example the locks after Lock, the climate after Start climate), at 3, 5, 10, 15, 30 and 60 seconds, stopping as soon as the car reports the change. Horn and Flash re-read nothing. Before, every command started a minute of full 5-second polls of about 24 calls each.
- After a trip, only the doors and locks are re-read, every 10 seconds for up to 5 minutes, until the car is locked; the rest is polled at the active interval. Before, everything was polled every 5 seconds for those 5 minutes.
- Diagnostics show more about each live update stream: whether it is connected, how many connections and readings there have been, how many were pushed updates, and when the last arrived. A stream now counts as proven as soon as a second reading arrives, rather than only when its connection closes.
- The car no longer counts as in use just because it is unlocked or reports the Inactive usage mode. Both cars report Inactive while charging, so a car on the charger was polled every minute all night. In use now means Convenience, Active, Driving, Engine on or Engine off, a door or window open, the alarm, charging or the climate running.
- Health, fuel and the parked location are read every 15 minutes while the car is parked, and on every poll while it is in use or just after a trip. Weather is read every 15 minutes, or every 5 while the car is in use.
- The car record (powertrain and capabilities) is re-read once a day. It used to be read only when Home Assistant started.
- The Refresh button now reads everything: the slow readers (weather, software update, settings, charge locations), the trip journal and the car record. Before, it skipped anything still inside its slow-read window.
- A car that reports it is unreachable (power saving or no internet) for an hour is polled at three times the idle interval, at most every 30 minutes.
- A live update connection that times out after a quiet spell reconnects at once rather than backing off as if it had failed.
- Charge settings, charge and climate timers and engine remote start are read every 5 minutes instead of every 2 (and still straight after a change from Home Assistant).
- Once a live stream has proven Volvo pushes updates on it, what it delivers (battery, doors and locks, odometer, usage mode, climate, air purification, parked location) is polled only every 30 minutes as a safety net, and charging alone no longer needs the 1 minute poll when the battery stream is proven.

### Added

- The parked location is a live update stream too (StreamLastParkedLocations), so a new parking spot shows up when Volvo sends it rather than at the next poll.
- When Volvo answers "too many requests" (HTTP 429 or gRPC RESOURCE_EXHAUSTED), polling pauses for 5 minutes, then 10, 20 and up to an hour if it happens again; entities keep their last values meanwhile. Diagnostics show how often it happened.
- Diagnostics count the requests made to each Volvo API method since setup, with a daily rate once an hour has been counted, so the effect of the poll settings can be measured.
- A stream whose task stopped, or whose connection stays open but delivers nothing for three idle intervals (15 minutes by default), is restarted after the next good poll.

## 0.5.7 (29 November)

### Added

- Outdoor temperature has the weather condition at the car as two attributes: `condition_code` (the number Volvo sends) and `condition` (Cloudy, Partly cloudy, Sunny, Rainy or Snowy). Names from the Volvo app; the XC40 sent 1, 3 and 4.
- Software update shows how long the offered update takes to install (`estimated_install_minutes`; the XC40 reported 90 for 5.2.16) and, when Volvo sends them, how far ahead an install can be scheduled (`earliest_schedule_minutes_ahead`, `latest_schedule_minutes_ahead`) and `reschedule_limit_minutes`.

### Changed

- The Climate target temperature setting shows the temperature the car reports while the climate runs (the XC40 sends it only then). The saved setting, which the next start sends, is on its `saved_setting` attribute.

### Fixed

- Software version showed the *offered* update while one was waiting, because it read OTA discovery first. It now shows the installed version from the car record (re-read every 6 hours and right after an install), as the app's Garage screen does, and the update entity's installed version follows the car record too, so it catches up even when Volvo never reports the install as completed. Same fix as upstream Polestar #43 (kildahldev e96711e).
- Charging status showed no state for the detailed states only the newer status field has: charge level good to go, charging en route, charging to minimum level, scheduled charging will or can't finish in time, smart charging won't finish in time, and discharging to home (V2H) or to devices (V2L). They now show, with translations.

## 0.5.6 (29 November)

### Added

- Engine remote start, for petrol, diesel and plug-in hybrid cars that report it: an Engine remote start status sensor (off, starting, running, stopping, with start and end times), an Engine remote start refused sensor with the car's reason (key in car, door open, not in Park, low fuel and so on), an Engine remote stop button, and an Engine remote start run time setting, which starts at the car's own default and is sent with every start. Never created on an electric car. Experimental until a hybrid owner confirms.
- Parking climate timers, as calendars: one per timer slot, up to three (fewer if the car allows fewer), in the Configuration category and off by default. Add, move or delete an event to set, change or delete the timer in the car; a weekly repeat on chosen days is supported. A timer switched off in the app shows no event (its details are on the calendar's attributes); creating an event in its slot replaces it and switches it on. Hidden on cars that report no weekday timers. Experimental until tested from Home Assistant.
- Target SoC mode select (Daily, Long trip, Custom), only on cars that report `supportsTargetChargeLevelPresets`, such as the EX30, EX90 and Polestar 4. The XC40 does not, so it never appears there.
- At charge location binary sensor, on when the car is parked at one of the charge locations saved in the app, with the location's name and arrival time as attributes. It is only created once the car has a saved charge location.

### Changed

- The README said Engine remote start runs the cabin climate on an electric car. It is hidden on electric cars.

### Fixed

- Commands that set a time or a charging setting sent a fixed UTC+10 time zone. They now send Home Assistant's own offset, so the charging schedule is no longer an hour out during daylight saving or outside eastern Australia.

## 0.5.5 (29 November)

### Changed

- The Time to target charge sensor is now called Time to charge for trip. The car's field is the charging time to a target distance, probably set by navigation when the next leg needs a charge, not the time to reach Target SoC. The entity ID is unchanged.
- The Charge now binary sensor is now called Charging schedule overridden, which says what it shows: on while charging was started in spite of the charging schedule. Off while the car charges normally. The entity ID is unchanged.
- README: install steps for the Home Assistant 2026.11 Marketplace (Settings → Marketplace → Add from link), with the HACS steps kept for 2026.10 or older.
- CI runs the HACS validation check, and the issue templates point to Settings → Marketplace.

## 0.5.4 (29 November)

### Added

- Fuel sensors for petrol and plug-in hybrid cars: Fuel amount, Fuel range, Average fuel consumption (trip) and (auto), and Fuel level % when the car reports its tank size. They are never created, or read, on an electric car. The fuel endpoint was found and tested on an XC90 T8 by the reporter of seiken27/ha-volvo-au#9. Experimental here until a hybrid owner confirms.
- On a car with an engine, the Charge port sensor is called Fuel filler flap (the car reports one lid).
- Open sunroof and Close sunroof buttons, for cars that report `supportsRemoteSunroofControl`. Experimental until tested on a car.

### Fixed

- The Charging switch showed off while the car was charging. It now reads the car's newer charging status value correctly.
- The climate switch's `action` attribute now shows cooling or heating. The car sends it in the `ventilation` field, which wasn't being read.

### Changed

- Removed `custom_components/volvo_au/en.json`, an old copy of the translations that Home Assistant never read (it reads `translations/en.json`), and a few unused imports.

## 0.5.3 (28 November)

### Fixed

- **A refused command says "in use" plainly.** While the car is being driven, a command now fails with "The car is in use, so it can't take commands", instead of calling the car offline or repeating "in use" twice. A car that really is offline gets "The car has been offline since 20:18 (…)".

### Changed

- **Live updates are no longer marked experimental** in the options dialog. They have been tested on an XC40, and every stream it offers pushes updates. The dialog also says live updates bring most changes and polling fills in the rest.

## 0.5.2 (28 November)

### Changed

- **The trip sensors say which trip they follow.** The car sends these for the trip meter you reset yourself, so they're now called Trip meter (manual trip), Average speed (trip) and Average consumption (trip), next to Trip meter (auto) and Average speed (auto). Only the display names change: entity IDs, history and automations stay the same.

## 0.5.1 (28 November)

### Added

- **Diagnostics ask for the car's official images.** The Volvo app shows pictures of the actual car, as built, from an image service the integration doesn't use yet. Downloading diagnostics now lists the image links and the paint colour, to see whether they'd make a good device picture. The links expire after a while.

## 0.5.0 (28 November)

### Added

- **Has the car got the change yet?**
  - The Charging schedule switch has a `sync_status` attribute: `synced` once the car has the change, or `syncing`, `retrying`, `retrying_car_offline` or `error` while it hasn't. It also shows `updated_at`, `changed_by` (`mapp` for the app, or `car`) and, when the backend sends one, `sync_message`. Until now a pending change looked the same as an applied one.
  - Target SoC and Charge current show `updated_at` and `changed_by`. These settings have no sync status.
  - Climate timers aren't included, because neither car sends a sync status for them.

 
- **Air purification last cycle has attributes:**
  - `started_at`: when the cycle started.
  - `measured_at`: when the cabin air was last measured.
  - `air_quality_index`: the car's own index.
  - `pm2_5`.
  - `last_cycle_valid`.
  - `air_filter_health`, when the car reports it.

  An XC40 sends 0 for both readings, so those two stay hidden until it measures something.
- **Climate time remaining shows the longest climate run** as `max_runtime_minutes`, from the car record (30 on an XC40).
- **Charge now.** A binary sensor shows whether charge now is overriding the charge timer, from the same state the app reads (`GetEnabledOverrideChargeTimerAction`). Its attributes say the exact state, including pending, and which charge-now button the app offers (`charge_now`, `resume_schedule` or `not_applicable`). It's shown when the car record says `supportsChargeNowTimerOverride`, as an XC40's does.
- **Last charging error.** A diagnostic timestamp sensor listens to the backend's error stream, which stays silent until the car can't apply a change to charging or the climate timers. It then shows when that happened, with `setting`, `error` and `action` attributes, for example charge now, `car`, `start_override_charge_timer`. Its state changes, so automations can trigger on it. It runs with the live updates option.
- **The software update shows when the current software was installed.** An `installed_at` attribute comes from a field in the gRPC car record that neither app names (92); the REST car record doesn't have it. On an XC40 it's 4 Oct 2026, about 47 s after the 5.2.16 install finished. It's read every 6 hours and right after an install completes.
- **Vehicle info shows the data sharing consent:** `data_sharing_enabled`, `data_sharing_car_in_sync` and `data_sharing_read_only`. Remote commands can fail while it's off. Read every hour.
- **The VIN sensor shows the vehicle type code** from the car record: 536 for an XC40 / EX40, 534 for a Polestar 2.
- **Diagnostics include a few read-only calls the integration doesn't poll,** made once when diagnostics are downloaded: car preview, the gRPC car record (with fields the REST record leaves out, such as 43, 44, 45 and 92), Plug & Charge on/off, connected car contract and the error stream. Their fields are shown by number. The battery pack serial, PCID, visual ID and registration are removed from every value, not only from known keys.
- **The software update shows its full release notes.** Volvo sends the app's release notes with the update details; the update entity now offers them under "Release notes", converted from Volvo's markup to plain text. The short summary is unchanged.
- **The car tracker says when its parked position is out of date.** A `location_stale` attribute carries Volvo's own flag. It's true while the car is being driven, when the tracker still shows where it last parked, and clears once it parks again (seen on an XC40).

### Changed

- **The Cabin air quality index sensor is now called Cabin PM2.5.** It has always shown PM2.5 in µg/m³, not the car's air quality index, which is now the `air_quality_index` attribute on Air purification last cycle. Only the display name changes: the entity ID, history and automations are the same.

### Fixed

- **The OTA schedule's `relative_time` in diagnostics is now -2 when nothing is scheduled.** It used to show as 18446744073709551614, because the negative number was read as unsigned.
- **The alarm sensor now reads the car's alarm.** It looked for `alarmStatus`, which the car never sends. The car sends `alarm`, for example `ALARM_STATUS_IDLE` on a parked XC40, so Alarm triggered could never turn on. The old key is still read as a fallback.
- **The quick polling after a trip starts when the car is parked.** At the end of a trip the integration polls every 5 seconds for 5 minutes, so the lock state catches up when the car is locked, and checks the trip journal for the new trip more often. It used to wait for the car to report Abandoned, which an XC40 only does 7–10 minutes after parking, by when the driver has usually locked it and left. It now starts as soon as the car stops reporting Driving (or Engine on). A missing or unknown usage mode no longer counts as the end of a trip.
- **The tailgate lock reads the car's own tailgate lock signal.** It used to guess from the central lock and remember a tailgate unlock sent from Home Assistant, because no separate signal was known. The exterior reply carries `tailgateLock` (seen on an XC40), so it's used when present. After an unlock from Home Assistant, the lock shows unlocked until the car sends a newer reading. Cars without the signal keep the old behaviour.
- **The charge current slider follows the car's own range.** The car record says which currents the car accepts: 6–32 A on an Australian XC40, up to 48 A in North America. The slider was fixed at 6–32 A.
- **The Target SoC slider starts at the car's own minimum.** The car record says the lowest target charge level the car accepts (50 % on an XC40). The slider used to start at 20 %, so values the car would refuse could be picked. When the car record doesn't say, it still starts at 20 %.
- **Start charging, Stop charging, Charge current and Charge limit report it when the car's service says no.** These charging commands only checked that Volvo's server took the request, so a refusal looked like a success. Their reply is now read too: a charge-now reply with a validation, internal or not-found error, or a SetAmpLimit or SetTargetSoc reply that says the car is offline or reported an error, raises an error in Home Assistant. A reply without a status is let through as before. Volvo's replies to these commands are now logged at INFO, like the other commands, so we can confirm the format on a real car., from ericyew ([67952fd](https://github.com/ericyew/unofficial-polestar-api/commit/67952fdf5d5bf453d52fc3a7a992b613c288598b)).

## 0.4.1 (27 November)

### Added

- **Charging type** (none, AC, DC, wireless) and **Charger power status** sensors (battery fields 17 and 26). Read as `chargingType` and `chargerPowerStatus`, which an XC40 sends (Volvo's `NO_POWER_AVAILABLE` shows as No power); a car whose battery reply never has them gets them hidden on the first poll, like other features it lacks.
- **Cold battery status**, **Average speed (auto)**, **Unavailable reason**, **Any door open** and **Climate active**. Cold battery status is hidden on a car whose first battery reply says `UNSPECIFIED` (an XC40 does, like the Polestar 2), and Average speed (auto) on one that never sends it. Climate active follows parking climatization, so it is hidden with the other climate sensors on a car without it.
- Diagnostics downloads now also redact the battery pack serial number and Plug & Charge ID.

### Fixed

- **Time to full charge**, **Time to target charge** and **Time to minimum SoC** read 0 min when not charging, instead of unknown. Volvo's JSON reply leaves out fields that are 0.

## 0.4.0 (27 November)

### Added

- **Software update** entity: the update Volvo offers for the car, with its state, schedule and release title. **Install** starts it now, and the `volvo_au.schedule_ota` (delay in minutes) and `volvo_au.cancel_ota` services schedule or cancel it, using the Volvo app's own OTA scheduler (`ota_mobcache.SchedulerService`). The installed version comes from the car record and is kept across restarts. Install is offered only when the car says it allows remote install scheduling (an XC40 does). Reads correctly on an XC40 (5.2.16, up to date); install, schedule and cancel are untested, as no update was waiting.
- **Battery thermal event** binary sensor (safety): a high-voltage battery thermal event reported by the car (`batteryThermalEventTriggered`, health field 48, as named in the Volvo app, which has a help screen for it). The car leaves the field out when there is no event, so it reads off. Listed under Diagnostic.
- **Time to target charge** and **Time to minimum SoC** (diagnostic): the car's own charging time estimates (battery fields 9 and 19, as in the Volvo app).
- **Climate running status** (Active, Start attempt, Not running), **Climate request type** (diagnostic: now from car, now from remote, timer, keep climate) and **Climate time remaining**, from the parking climatization record the Climate switch already reads. Not yet seen from a real car.

### Fixed

- **Streamed values survive a failed poll.** When a poll could not read a section (an error or an empty reply) that a live stream had delivered, such as the odometer or battery, the poll wiped it until the next stream message. The streamed value is now kept. Same fix as ericyew's for Polestar ([0da9bc1](https://github.com/ericyew/unofficial-polestar-api/commit/0da9bc1b692d86bf5f115464cd1ed80f2829f6eb)).

### Changed

- **Charge port hidden on electric XC40 and C40.** On these cars (CMA platform, like the Polestar 2) the charge port status stays closed even with a cable in, so the sensor is disabled. It is decided from the car's model and engine type, as no capability flag covers it; you can still enable it.
- **Honk and flash is now Lights and horn, and Honk is now Horn**, as the Polestar app calls them (Flash lights already matched). The entity IDs are unchanged.
- **Boot and bonnet, not tailgate and hood.** Hood is now **Bonnet** (Australian and UK wording). The Tailgate binary sensor is now **Boot**, and the Tailgate control and Close tailgate buttons are **Open boot** and **Close boot**, matching Boot lock and the Australian wording. Their icons were blank (`mdi:truck-tailgate` is not a Material Design icon) and are now `mdi:arrow-up-box` and `mdi:arrow-down-box`. Only names and icons change; existing entity IDs stay.
- **Connection reads "In use" while the car is being used**, matching the Volvo app, instead of "Offline: car in use" ("In use from the app" for Volvo's remote-use reason). Volvo reports the car unavailable for remote commands while it is driven, so it never really was offline. Other reasons still read "Offline: …". The In use binary sensor is unchanged.
- **Entity sections tidied**: **12V battery**, **Brake fluid**, **Light status**, **Engine coolant low**, **Oil level low** and **Software version** move to Diagnostic (health warnings that normally read OK, and versions).
- **README:** an unofficial and unsupported warning at the top and a fuller Disclaimer, pointing to Volvo's official Home Assistant integration for the regions its API supports.
- Documentation uses GitHub alert boxes (note, tip, important, warning) for the points that matter.
- **FAQ: new Volvo sign-in page.** Since late November Volvo ID forwards sign-in to a new page on `auth.volvocars.com`. The integration works with it unchanged (tested 27 November with Reconfigure); the FAQ explains what to expect.

## 0.3.1 (21 November)

### Changed

- The `User-Agent` sent to Volvo is now `vca-ios/7.6.0` (was `vca-ios/6.9.0`), matching the current Volvo Cars app version.

## 0.3.0 (18 to 21 November)

### Read this before updating

- **Sensor states are now lowercase keys.** Charging status, Charger connection and Usage mode are enum sensors that report `charging`, `idle`, `scheduled`, `done`, `connected`, `disconnected`, `driving`, `engine_on` and so on, and the frontend shows translated text. Automations and dashboards that compare to `Charging`, `Idle` or `Connected` must use the lowercase keys. Charging status: `charging, idle, scheduled, discharging, error, smart_charging, done, smart_charging_paused`. Charger connection: `connected, disconnected, fault`. Usage mode: `abandoned, inactive, convenience, active, driving, engine_on, engine_off`. A value outside these lists shows as unknown and is logged once.
- **The Connection sensor state is short:** `Online`, `Offline: <short reason>` or `Unknown`. The longer explanation and `offline_since` are attributes.
- **Entities were removed or merged** (see Removed). Registry entries for them are deleted at setup.
- **Display names changed**, entity IDs did not. Cards that show the entity's own name will look different; cards with hand-typed names will not.
- **Why it is called "Volvo C3":** the integration uses Volvo's C3 services, the same ones the Volvo Cars app uses, not Volvo's official public API (which is not available in some countries, including Australia). Nothing in it is specific to one market, so it is named after the platform, not a country.
- The domain is still `volvo_au`. Changing it would orphan existing entries and entity IDs, so it is left for a later migration.

### Harmonised with Polestar C3

- Renamed to **Volvo C3** (display name, config flow titles, HACS name, README, class names). The integration works for more than Australian cars.
- Shared entity names in sentence case: Service required, 12V battery, Brake fluid, Washer fluid, Front left door and window (no hyphens), Charge port, Online, State of charge, Outside temperature, Time to full charge, Trip meter (auto) and (manual), Cabin air quality index, Flash lights, Honk and flash, Lock with reduced alarm, Charging amp limit, Target SoC, Climate target temperature, Front left seat heating (and the other seats and steering wheel), Climate, Air purification, Charging schedule with Charging schedule start and end, Boot lock. Tyre pressure sensors are "Front left tyre pressure" and so on.
- Icons copied from Polestar, including state-dependent icons on doors and problem sensors. Volvo no longer sets its own icon on the location tracker, Boot lock and Usage mode.
- Enum sensors with translated states, whole-number display by default for distance, range, battery, speed and times, entity categories (configuration and diagnostic), and the same attribute names for warnings.
- Same behaviour: Start charging is refused with a clear message when the car is not plugged in; Alarm triggered shows OK instead of Unknown when no alarm is reported; In use also follows "unavailable because the car is in use"; reconfigure flow; entity names come from translations; hidden entities for features the car says it lacks; diagnostics download.

### Added

- **Tyre warning:** one binary sensor. Attributes give each wheel's grade (`ok`, `very_low`, `low`, `high`) and pressure in kPa, only on cars that report individual pressures. Separate pressure sensors appear only on those cars.
- **Live Activities guide:** [docs/live-activities.md](docs/live-activities.md) has example automations for charging and climate Live Activities on iOS and Android.
- **Service required** attributes `service_urgency` (`almost_due`, `due`, `overdue`) and `service_reason` (`regular`, `engine_hours`, `distance`).
- **Command refusal reasons:** the car's reply to a command is now read. A refusal says why (privacy mode on, car being driven, another command in progress, timeouts) instead of looking like success. Not yet tested against a real refusal. A "car offline" status is not treated as a refusal because it was seen on commands that worked.
- **Driving journal (opt in):** Last trip sensor, Trips this month and Distance this month, and the services `get_trips` and `get_trips_summary`. Off by default because trips include places.
- **Live update streams** (experimental; each service falls back to polling).
- **Climate controls** for cars that support them (experimental, untested on a real car): target temperature and seat and steering wheel heating, applied the next time climate starts. Hidden on cars whose record says they are not supported (the XC40).
- **Diagnostics download** and a disabled-by-default Vehicle info sensor with the car record, VIN sensor, optional registration plate, stable device name.
- **Options:** idle and active poll intervals. Plugged in but not charging stays on the idle poll.
- **Per-tyre pressure sensors**, climate action attribute, Light status attributes, Charging switch, Honk button, Sunroof sensor only on cars that report a sunroof.
- When an account has several cars, only cars not set up yet are offered.

### Changed

- **Cabin air quality index** now reports PM2.5 in µg/m³ (PM2.5 device class), like Polestar's.
- **Target SoC, Charging amp limit and Charging schedule** are re-read every 2 minutes instead of every 15, so changes made in the Volvo app show up within about a poll (5 minutes idle, 1 minute while charging). The app does not push these.
- Slow-changing data (software, weather) is polled less often.
- Charging schedule and Boot lock names match Polestar.
- First-poll check: entities with no data from the car are hidden.

### Removed

- **Last seen sensor.** It changed every few seconds and filled the activity log. The Online sensor keeps `last_seen` as an attribute; Connection keeps `offline_since`.
- **Target SoC sensor.** The Target SoC number replaces it.
- The four per-wheel tyre warning binary sensors (replaced by Tyre warning with attributes).

### Fixed

- Alarm triggered no longer shows Unknown on cars that send no alarm state.
- A timed-out command is reported as such instead of an unexpected error.
