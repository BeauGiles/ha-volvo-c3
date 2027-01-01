# Volvo C3 compared to upstream

How Volvo C3 **0.6.6b5** (January 2027) differs from the project it was forked from, [seiken27/ha-volvo-au](https://github.com/seiken27/ha-volvo-au) **0.2.0** (24 August 2026, its latest release).

Both use the domain `volvo_au` and the services the Volvo Cars app uses. Upstream is written for Australian Volvo EVs, and worked out the sign-in and the services this builds on. The [README](../README.md#features) has the full feature list, including what is still experimental.

## Added

- **Sign in with your email and password** and the code Volvo emails you, in Home Assistant. Copying the address from your browser, as upstream does, still works.
- **Petrol, diesel and plug-in hybrid cars:** fuel sensors, and engine remote start where the car supports it (experimental).
- **Controls:** open and close windows, sunroof and boot, lock with reduced alarm, a separate horn, start and stop charging, and software update install and scheduling.
- **Climate:** parking climate timers (an option), and target temperature and seat and steering wheel heating on cars that support them.
- **Sensors:** alarm, connection and online status, last command, last charging error, climate action and time remaining, tyre pressures on cars that report them, weather with air quality and pollen, cabin air filter, when the software was installed, and car images.
- **Actions** to start the climate with settings, set the charging schedule, manage climate timers and saved charge locations, and list trips.
- **Driving journal** (an option): last trip, and trips and distance this month.
- **Live updates** streamed from Volvo's cloud.
- **Entities hidden** for features your car says it doesn't have.
- **12V battery level**, on cars that send it (experimental), and **Last successful update** (off by default).
- **Options** for poll intervals and live updates, a **Reconfigure** flow and a **diagnostics download**.

## Changed

- **Name:** **Volvo C3**, as it isn't specific to Australia.
- **Sensor states** for Charging status, Charger connection and Usage mode are lowercase keys (`charging`, `idle`, `connected`) with translated text in the frontend. Upstream stores `Charging`, `Idle` and `Connected`.
- **Names:** for example Battery is now **State of charge**, Climatization is **Climate**, Tailgate and Hood are **Boot** and **Bonnet**, and Charge current limit is **Charging amp limit**.
- **Cabin air quality index** is now **Cabin PM2.5**, in µg/m³.
- **Polling:** every 10 minutes when parked and 2 minutes when active, with live updates in between. Upstream polls every 5 minutes and 1 minute. A plugged in car that isn't charging no longer counts as active.
- **Device name** for a new install is the model and the last 6 characters of the VIN. Upstream uses the registration plate when the car has one.

## Fixed

These behave differently in upstream 0.2.0:

- A command that fails shows an error in Home Assistant. Upstream logs a warning.
- **Boot lock** reads the car's own boot lock signal instead of working it out from the central lock.
- The **Target SoC** and charge current sliders follow your car's own limits instead of fixed ones.
- **Software version** shows the installed version, not one that is waiting to be installed.

## From an upstream pull request

Some of the differences above started as John White's [pull request to upstream](https://github.com/seiken27/ha-volvo-au/pull/7), still open on 25 December 2026: opening and closing the windows and boot, start and stop charging, lock with reduced alarm, engine remote start, the Online and Connection sensors, and errors when a command fails.

## Removed

| Upstream entity | In Volvo C3 |
|---|---|
| Target SoC sensor | **Target SoC** number |
| Charge current limit sensor | **Charging amp limit** number |
| Four tyre warning binary sensors, one per wheel | one **Tyre warning**, with each wheel as an attribute |

## Switching from ha-volvo-au

Both use the same folder, `custom_components/volvo_au`, so only one can be installed at a time.

To keep your sign-in, entity IDs and history, replace upstream's files with Volvo C3's and restart Home Assistant. **Don't delete the integration** under **Settings → Devices & services**. In HACS, that means removing the upstream download, then adding this repository and downloading it (see [Install](../README.md#install)).

After switching, check:

- automations and dashboards that compare against `Charging`, `Idle`, `Connected` or another capitalised state;
- anything that used one of the removed entities above.
