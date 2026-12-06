# Testing: what needs confirming

Features marked 🧪 in the [README](README.md#features) work in tests but haven't been confirmed on enough real cars. If your car can check one, please try it and tell us with a [Car report](https://github.com/BeauGiles/ha-volvo-c3/issues/new?template=car_report.yml), naming the feature. A short "works on my XC60" helps as much as a bug report. The README's table covers both integrations: 🧪 marks in the Polestar C3 column are in [Polestar C3's TESTING.md](https://github.com/BeauGiles/ha-polestar-c3/blob/main/TESTING.md).

**Before reporting a problem**, turn on debug logging (Settings → Devices & services → Volvo C3 → Enable debug logging), try the feature again, then download the log and the diagnostics file and attach them. Both leave out the VIN, location and IDs, but read them before you post.

## Can be checked on the maintainer's cars

These need only an XC40 Recharge or a Polestar 2, and will be ticked off first.

| Feature | How to check |
|---|---|
| Adding a timer with `set_climate_timer` | Target the car (not a timer switch) and add a one-off timer. It should land in the first empty slot and show in the app, at the right time of day. Fill every slot, then try once more: it should say all slots are in use. |
| Changing a timer with `change_climate_timer` | Target a timer's switch and give only a new ready time. The app should show the new time with the days and repeat unchanged, and Last command should say "Change climate timer". |
| One-off timers after they run | Set a one-off timer (repeat off) and let it run. Does its switch stay on afterwards (the XC40's did, 6 Dec), and does it run again the next week if left on? |
| Replacing a timer switched off in the app | Switch a timer off in the app. Add an event in that timer's calendar: it should replace the timer and switch it on. |
| Time zone | Set the charging schedule and check the time in the app matches (timers are confirmed). Most useful just after the clocks change. |
| Software update: schedule, install, cancel | When an update is offered, schedule it, cancel it, then install it. Each should match the app. |
| Time to charge for trip, time to minimum SoC | Plan a trip in the car that needs a charge stop, or set a minimum SoC on a charge location. Note when each sensor gets a value. |

## Needs other owners

| Feature | Cars | How to check |
|---|---|---|
| At charge location | Cars with charge locations saved in the app (the XC40 has none) | After restarting Home Assistant, the sensor should appear and turn on when the car is parked at one. |
| Engine remote start and stop, run time | Petrol, diesel or plug-in hybrid | Set the run time, start the engine, then stop it. Does it run for the set time, and does the Engine remote start sensor go Starting → Running → Off? |
| Why a start was refused | Petrol, diesel or plug-in hybrid | Try a start with the key in the car or a door open. Does the Engine remote start refused sensor show the reason? |
| Fuel sensors | Petrol or plug-in hybrid | Compare fuel amount, level and range with the car's display. Is the tank size right? |
| Target SoC mode | Cars with presets in the app, such as the EX30 and EX90 | Switch between Daily, Long trip and Custom. Does the app follow, and does Target SoC change to match? |
| Seat and steering wheel heating | Cars that can set them in the app (not the XC40) | Set each one, start the climate, and check the car uses the setting. |
| Battery thermal event | Any | Tell us if this sensor ever turns on, and what the car showed. |

## Confirmed

Features move here, with the car and month, once confirmed. Then their 🧪 comes off in the README.

- Boot open and close: XC40, Nov 2026
- Sunroof open and close, windows, flash lights: XC40, Nov 2026
- Weather condition, outside air quality and pollen: XC40, Dec 2026
- Parking climate timers (switches, calendars, Next climate timer, deleting a timer, timers made in the app showing up): XC40, Dec 2026
- Time zone for timers (AEDT): XC40, Dec 2026
- Live updates: XC40, Dec 2026
- Last command, including timer changes: XC40, Dec 2026
- Charging status through a whole charge (no flicker to idle; unplugging shows at once): XC40, Dec 2026
