# Testing: what needs confirming

Features marked ◯ in the [README](README.md#features), and 🧪 in the comparison with Polestar C3, work in tests but haven't been confirmed on enough real cars. If your car can check one, please try it and tell us with a [Car report](https://github.com/BeauGiles/ha-volvo-c3/issues/new?template=car_report.yml), naming the feature. A short "works on my XC60" helps as much as a bug report. The [comparison](docs/compared-to-polestar.md) covers both integrations: 🧪 marks in the Polestar C3 column are in [Polestar C3's TESTING.md](https://github.com/BeauGiles/ha-polestar-c3/blob/main/TESTING.md).

**Before reporting a problem**, turn on debug logging (Settings → Devices & services → Volvo C3 → Enable debug logging), try the feature again, then download the log and the diagnostics file and attach them. Both leave out the VIN, location and IDs, but read them before you post.

## Can be checked on the maintainer's cars

These need only an XC40 Recharge or a Polestar 2, and will be ticked off first.

| Feature | How to check |
|---|---|
| Sign in with a wrong code | Use **Reconfigure**, choose **Sign in here with email and password**, and enter a wrong code. It should ask again. |
| Software update: schedule, install, cancel | When an update is offered, schedule it, cancel it, then install it. Each should match the app. |
| `pending_target` on Target SoC | While the car is asleep, change the charge limit in the app or Home Assistant, then press Refresh. The attribute should show the new limit until the car takes it, then go away. |
| Climate action: Heating | Run the climate on a cold morning (or let a timer run). Climate action should show Heating, then Off once it stops. |
| Time to charge for trip, time to minimum SoC | Plan a trip in the car that needs a charge stop (for example with Google Maps sending you to a DC fast charger), or set a minimum SoC on a charge location. Note when each sensor gets a value. The Volvo app added "how long to charge before you can continue" for the EX90 and ES90 (6.9.0), so newer cars may be the only ones that send it. If it stays at 0 for the whole trip, treat it as not supported on that car, not as a bug. |

## Needs other owners

| Feature | Cars | How to check |
|---|---|---|
| Charge location actions | Cars with charge locations saved in the app (the XC40 has none) | The actions refuse until the car has a saved location, so save one in the app first. Then call `create_charge_location` while parked, and `update_charge_location` and `delete_charge_location` with an id from the **At charge location** sensor's `locations` attribute. The app should follow each. |
| At charge location | Cars with charge locations saved in the app (the XC40 has none) | After restarting Home Assistant, the sensor should appear and turn on when the car is parked at one. |
| Engine remote start and stop, run time | Petrol, diesel or plug-in hybrid | Set the run time, start the engine, then stop it. Does it run for the set time, and does the Engine remote start sensor go Starting → Running → Off? |
| Why a start was refused | Petrol, diesel or plug-in hybrid | Try a start with the key in the car or a door open. Does the Engine remote start refused sensor show the reason? |
| Fuel sensors | Petrol or plug-in hybrid | Compare fuel amount, level and range with the car's display. Is the tank size right? |
| Target SoC mode | Cars with presets in the app, such as the EX30 and EX90 | Switch between Daily, Long trip and Custom. Does the app follow, and does Target SoC change to match? |
| Seat and steering wheel heating | Cars that can set them in the app (not the XC40) | Set each one, start the climate, and check the car uses the setting. |
| Start climate action with settings | Cars that take a temperature or seat heating when the climate is started remotely (not the XC40) | Call `start_climate` with a temperature and a seat level. Does the car use them, and does the app show them? |
| Climate timer settings | Cars that set a temperature or seat heating on a climate timer in the app (the EX30 and EX90) | Turn on the climate timers option. Do the Timer target temperature, timer heating and Timer battery preconditioning entities show what the app shows? Change one: does the app follow, and does the next timer use it? |
| Battery energy available, energy gain when warm, discharge power limit | Cars that report them (not the XC40 or Polestar 2) | Attach the diagnostics from a cold and a warm battery, with the state of charge. Do the values look right for the battery's size? |
| Cabin air filter rating and replacement alert | Cars that rate their filter (not the XC40) | Does the rating match the app, and does the alert turn on at moderate or poor? |
| Battery thermal event | Any | Tell us if this sensor ever turns on, and what the car showed. |
| Manual battery preconditioning | Cars that show a Start preconditioning button in the app (the EX60 after its latest update, likely the EX90) | Is there a **Battery preconditioning** switch and status sensor? Turn it on: does the app show a session, and does the status follow? Turn it off again. If there is no switch but the app has the button, send the diagnostics. |
| Charge location entities | Cars with charge locations saved in the app (the XC40 has none) | Change each entity of a location (minimum charge level, current limit, optimised and bi-directional charging): does the app follow? Change one in the app: does the entity? |
| One climate timer controls | Cars that allow one climate timer (the Polestar 4) | With the climate timers option on, set the departure time, turn repeat weekly on and pick days. Does the app show the same timer? |
| 12V battery level | An EX30 or EX90 | Is there a **12V battery level** sensor, and does it match what the app or another tool shows at the same time? Send a [Car report](https://github.com/BeauGiles/ha-volvo-c3/issues/new?template=car_report.yml) with the result. If there isn't one, attach the diagnostics. |

## Help wanted: Volvo IDs from the Americas

A Volvo ID made in the US, Canada or another country Volvo lists under "Americas" can't be used yet. Volvo's sign-in now asks "Choose where to sign in", and the integration always chooses "All other countries". We need someone with an Americas account and car to help add it. What we don't know:

- **Sign-in:** which pages and addresses follow after choosing "Americas" (Volvo calls it "Volvo ID Americas"), and whether they ask for an emailed code.
- **Car data:** which server the Volvo Cars app uses for cars there. The integration asks Volvo's server lookup and uses its answer, or the Asia-Pacific one if that fails. We don't know what it answers for an Americas account.

If you can help, [open an issue](https://github.com/BeauGiles/ha-volvo-c3/issues) with your country and car model. Don't post your password, one-time codes, VIN, or any full address from the sign-in, as these can contain private codes.

## Confirmed

Features move here, with the car and month, once confirmed. Then their 🧪 comes off in the README.

- Sign in with email, password and the emailed code: XC40, Dec 2026
- Boot open and close: XC40, Nov 2026
- Sunroof open and close, windows, flash lights: XC40, Nov 2026
- Weather condition, outside air quality and pollen: XC40, Dec 2026
- Parking climate timers (switches, calendars, Next climate timer, deleting a timer, timers made in the app showing up): XC40, Dec 2026
- Time zone for timers and the charging schedule (AEDT): XC40, Dec 2026
- Live updates: XC40, Dec 2026
- Last command, including timer changes: XC40, Dec 2026
- Charging status through a whole charge (no flicker to idle; unplugging shows at once): XC40, Dec 2026
- Adding a timer with `set_climate_timer` (targeting the car, first empty slot), changing one with `change_climate_timer` (only the time changes), and the error when all 8 slots are in use: XC40, Dec 2026
- Replacing a timer switched off in the app (an event in its calendar replaces it and switches it on): XC40, Dec 2026
- One-off timers switch themselves off after they run (12:30 timer, off at 12:30:07): XC40, Dec 2026
- Climate action (Cooling, then Off) and Home Assistant showing a one-off timer switched off soon after its climate ends: XC40, Dec 2026
- Lock then unlock within 5 seconds, and the other way round: XC40, Jan 2027
- One-off climate timer: off soon after its climate ends, and **Next climate timer** clears instead of showing next week: XC40, Jan 2027
- Charging current's `phases` on single-phase AC (1, on a 10 A portable charger): XC40, Jan 2027.
- Charging current's `phases` on three-phase AC (3): XC40, Jan 2027
- Set and clear charging schedule actions (`set_charge_timer` with a new start time, then `clear_charge_timer`; the app followed): XC40, Jan 2027
- `volvo_au.start_climate` (a plain start, as the XC40 takes no settings): XC40, Jan 2027
- A climate command right after its opposite (the Climate switch tapped on then off, and off then on, 2 seconds apart; the car ended up as last asked and the switch never flipped back): XC40 with Volvo C3 0.6.6b6 and Polestar 2 with Polestar C3 0.7.4b6, Jan 2027
- Start and stop charging (the Charging switch, with the car waiting on its schedule): XC40 with Volvo C3 0.6.6b7, Jan 2027
- Last successful update: XC40, Jan 2027
- Start air purification, the charging schedule (enable, disable and change it), and the start climate and charging schedule actions: S60 T8 Recharge 2024, Jan 2027
