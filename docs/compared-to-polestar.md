# Volvo C3 and Polestar C3

Volvo C3 and [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3) talk to the same Volvo Cars C3 platform, so most features are the same. 

✅ supported · 🧪 experimental (limited testing: see [TESTING.md](../TESTING.md) to help confirm it) · ◐ only on cars that report it · ➖ not available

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
| Last successful update (when a poll last got an answer, even with nothing new; off by default) | ✅ | 🧪 |
| Saved charge locations, "at charge location" | 🧪 ◐ | 🧪 ◐ |
| Parked location, with address | ✅ | ✅ |
| Live location while driven, on cars that report it | ➖ | ◐ |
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
| 12V battery level (%), on cars that send it | 🧪 | 🧪 |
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
4. Which setting the car couldn't apply, and why. Listened for during the 5 minutes after plugging in and after a command from Home Assistant, so an error from a change made in the app later in a charge may show only in the app.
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
| Actions: start climate with settings, set and clear the charging schedule | ✅ | ✅ |
| Start and stop charging | ✅ | ✅ |
| Parking climate timers: switches and next timer (opt in) | ✅ | ✅ |
| Parking climate timers: calendars (opt in) | ✅ | ✅ |
| Parking climate timers: temperature, heating, battery preconditioning (opt in) | 🧪 ◐ | ◐ |
| Software update: schedule, install, cancel | 🧪 | ✅ |
| Manage saved charge locations (services) | 🧪 ◐ | 🧪 ◐ |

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

A command is refused before it is sent while Volvo reports the car offline, because Volvo's server accepts it anyway and nothing would happen.
