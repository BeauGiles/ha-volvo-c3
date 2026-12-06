# Changelog

All notable changes to Volvo C3 (domain `volvo_au`). This integration and [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3) talk to the same Volvo C3 backend and were brought in line with each other on 18 and 19 November 2026, so most entries here have a matching entry in the Polestar changelog.

Dates are 2026.

## Unreleased

### Changed

- The Climate timers option and README say what the XC40 actually does with timers: 22°C, and seat and steering wheel heating on by themselves when it's cold outside. They used to say the settings stay in the Volvo app, which has none.
- README: Live updates is no longer called experimental. Feature table: Weather condition, air quality and the timer calendars are marked supported on both cars; the adaptive polling note says charging only speeds up polls when the battery isn't streaming.
- `set_climate_timer` always adds a new timer, in the car's first empty slot, and says so when all slots are in use. Target the car, or any of its entities (a Climate timer switch, say): the target only says which car. It used to replace the timer in the targeted switch's slot. An assistant such as Assist or Claude can now add a timer without finding a hidden empty slot.
- New `change_climate_timer` action: changes the timer of a Climate timer switch or timer calendar in place, only the fields given (ready time, days, repeat, on or off). Last command shows it as "Change climate timer". To change a timer from an automation, use this instead of `set_climate_timer`.
- The `set_climate_timer` **Ready at** field reads "When you plan to leave. The car is ready by then.", as the Volvo app asks it.
- README: deleting a timer moves the later timers down a slot.

### Fixed

- Slow reads come as often as they should. Each one slipped a poll every time: with the 10 minute poll, hourly reads (air quality and pollen, software) came every 70 minutes and 30 minute reads (charge and timer settings) every 40. A read now counts as made at the start of its poll, and a read between polls (after a command, the Refresh button, a live update) as made at the poll before. No extra requests.
- Diagnostics name REST requests by their path: the air quality read is counted as `air-quality/current-conditions` and the car record as `car-information/car` under `api_calls`, instead of `{vin}` and `car`.

## 0.5.16b10 (5 December)

### Changed

- Outside air quality and pollen are now attributes of the **Weather condition** sensor instead of a sensor each, so they no longer crowd the device page: `air_quality` (good, moderate or poor), `air_quality_index` (only where the provider gives one), `air_quality_time`, each pollutant's concentration (`pm25`, `pm10`, `no2`, `o3`, `co`, `so2`) with `<pollutant>_level`, `pollutant_unit`, and `pollen_<type>` (none to very high). The separate sensors from 0.5.16b9 are removed when the integration loads. Still one request an hour. Matches Polestar C3.
- Climate timer switches are under **Configuration** on the device page instead of Controls. They still work in automations and dashboards as before. Matches Polestar C3.

## 0.5.16b9 (5 December)

### Added

- **Outside air quality and pollen** at the car's location, as the app's air quality card shows them. Read hourly from `GET /air-quality/current-conditions/{vin}` on the same host and sign-in as the other REST calls (the Volvo app's OutsideAirQualityService). Sensors appear only for what the reply holds, so they vary by country and season. Matches Polestar C3.
  - **Outside air quality**: good, moderate or poor (the worst pollutant), with each pollutant's level as attributes.
  - **Outside air quality index**: only where the provider gives an index. In Australia it sends none (-1), so this sensor doesn't appear.
  - One sensor per pollutant (PM2.5, PM10, nitrogen dioxide, ozone, carbon monoxide, sulphur dioxide) with its concentration in µg/m³ and its level as an attribute.
  - One sensor per pollen type (grass, birch, ragweed, alder, ash, oak, olive, pine, mugwort, cottonwood, hazel), from none to very high, with the plants' levels as an attribute.
  - Where it isn't offered (403 or 404), nothing is added and it is asked again once a day or with the Refresh button, as on Polestar C3.
- **Weather condition** sensor: cloudy, partly cloudy, sunny, rainy or snowy, from the weather report the outside temperature already comes from (it was an attribute of Outside temperature). The icon follows the state (mdi:weather-cloudy, -partly-cloudy, -sunny, -rainy, -snowy, from `icons.json`); entity ID `sensor.<car>_weather_condition` in both integrations. Unknown when the car doesn't send one. Matches Polestar C3.

## 0.5.16b8 (5 December)

### Fixed

- Turning a climate timer off from Home Assistant now switches it off. The timer was sent without its on/off field when off (and without any other field that was 0), and Volvo keeps the old value of a field that is missing, so the timer stayed on although Volvo answered "sent". Every field is now sent, as Polestar C3 already did.

## 0.5.16b7 (5 December)

### Changed

- Climate timer switches and calendars are named after their timer, as the app lists them: **Climate 07:00 Mon–Fri**, **Climate 16:00 Sun (once)**, **Climate calendar 07:00 Mon–Fri**. The name follows the timer when it changes in the app; entity IDs stay `climate_timer_1`, `parking_climate_timer_1` and so on, so automations are unaffected. Calendar events use the same name. Matches Polestar C3.
- Empty timer slots are hidden instead of disabled, and show again by themselves when a timer is added to them (from the app or with `set_climate_timer`). Slots that were added disabled are enabled and hidden once, which reloads the integration once after updating. Slots you disabled or hid yourself are left alone.

## 0.5.16b6 (5 December)

### Added

- **Climate timers option** (off by default, under Configure), like the driving journal. It turns on everything for the parking climate timers; with it off the timers are not read at all (one request fewer every 5 to 30 minutes). If a timer calendar was enabled before this version, the option is turned on for you, so nothing disappears. Matches Polestar C3 0.6.11b6.
- **Climate timer switches**, one per slot: turn a timer on or off without deleting it, as the app's timer list does. Attributes give the ready time, days, repeat and `sync_status` (`synced`, or `pending` until the car has the change).
- **Next climate timer** sensor: when a switched-on timer next has the car ready, with that timer's details as attributes.
- **`set_climate_timer` and `delete_climate_timer` actions**, targeting a Climate timer switch. `set_climate_timer` can set a one-off timer on several days (runs once, on the next of them), which a calendar event can't express.

### Changed

- Up to eight timer slots (as many as the car allows; the XC40 allows eight) instead of three, so timers made in the app in slots 4 to 8 show up. Three when the car record doesn't give a number, as before; none (and no timer requests) on a car that says it has no weekday timers, even with the option on. A slot that holds a timer when the integration starts is enabled by default; empty ones are added disabled.
- Setting a timer checks the car allows it first: repeating timers need `supportsParkingClimatizationRepeatedWeekdayTimers`, one-off timers `supportsParkingClimatizationUnrepeatedWeekdayTimers` (both true on the XC40).

## 0.5.16b5 (30 November)

### Added

- A Last command sensor (diagnostic) shows how Volvo answered the last command sent from Home Assistant: Sent, or Failed with the reason ("privacy mode is on in the car", "another command is still in progress", "no final answer from the car after 60 s" and so on). Done and Delivered show only if Volvo's reply says so; for commands that worked it has so far only said it took them. Attributes give the command ("Unlock", "Start climate", "Set amp limit" and so on), the reason and when it was sent. Commands from the Volvo Cars app don't show here. Polestar C3 has the same sensor, and the Volvo car card uses it to say why a command failed.

### Changed

- The climate, air purification and charging schedule switches, the charging schedule times, and the amp limit and target SoC numbers now report a command Volvo refused as an error, like the buttons and locks already did. They used to only write a warning to the log, so the switch or dashboard looked as if it had worked.

## 0.5.16b4 (30 November)

### Fixed

- Stopping the climate a few seconds after starting it could leave it running: Volvo accepts the stop, but if the car hasn't begun the start yet it starts anyway and runs its full session (seen on a Polestar 2 on the same backend). When a stop is sent within a minute of a start that the car hasn't reported yet, and the car then reports the climate starting or running within 90 seconds, the stop is sent once more. Matches Polestar C3 0.6.11b3.

## 0.5.16b3 (30 November)

### Changed

- The Charging status sensor waits 15 seconds before showing a drop from charging to idle while the car is still plugged in. The car sometimes reports idle for 5 to 10 seconds in the middle of a charge, which made dashboards flicker and set off automations waiting for charging to stop. Unplugging, done and every other change still show at once.

## 0.5.16b2 (29 November)

### Added

- A Car images sensor with every picture Volvo has of the car as built (paint, wheels and trim), read with one request a day. Each picture is an attribute named after it, such as `exterior_studio_side_left`, `exterior_studio_rear`, `interior_studio_driver`, and the app's top-view layers (`top_view_component_lfdo` for the left front door open, `top_view_component_chargingcable_charging`, and so on; a layer with several frames is a list). `exterior_back`, `exterior_front`, `exterior_side_left` and `exterior_side_right` repeat the studio pictures under the names Lovelace car cards look for, and `paint_colour` gives the paint as a hex colour. The state is the number of pictures and the sensor's own picture is the car. The links load in the browser straight from Volvo, and the attributes are kept out of the recorder database.

### Changed

- Cars without a charging plug (petrol, diesel and mild hybrid) no longer get battery and charging entities, battery stream or charging reads. A car counts as having no plug when its record gives an engine type of plain petrol or diesel (Volvo's public API gives plug-in hybrids their own fuel type, and mild hybrids plain petrol or diesel), or an engine and a battery capacity of 0, or when a car with an engine answers its first battery read without a charge level (checked once, at start-up; a failed read doesn't count). This is an assumption, as no such car has been tested yet. An electric car is never counted, and a hybrid whose record and battery read don't say keeps everything, as before. Hidden: state of charge, range, charging status, charger connection, charging type, charger power status, cold battery status, charging power, current and voltage, time to full, time to charge for trip and to minimum SoC, average energy consumption, Plugged in, At charge location, Charging schedule overridden, Last charging error, the Charging and Charging schedule switches, charging schedule times, target SoC and its mode, and the charging amp limit. The Fuel filler flap stays. Entities hidden this way are disabled, not deleted, and come back by themselves if the record changes.

## 0.5.16b1 (29 November)

### Changed

- The 10-minute poll no longer re-reads the battery, odometer, doors and locks, availability, climate and air purification while their live stream has delivered in the last 10 minutes. Each stream connection opens with the car's current state, but the poll only trusted streams that Volvo had pushed an update on, and while parked none do, so these six were read twice: by the stream every 7 minutes and by the poll every 10. On the test car that is about 900 fewer requests a day while parked (around 3,350 down to 2,450). A stream that stays open without sending anything is still polled after 10 minutes.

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
