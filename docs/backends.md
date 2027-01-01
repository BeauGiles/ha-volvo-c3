# Backends and services

Volvo C3 talks to **C3**, Volvo Cars' connected-car platform. It is the only backend the Volvo Cars app uses, for every model including the EX30 and EX90, so there is nothing to choose between. Polestar also has a second one, **PCCS**, which Volvo doesn't use: see [Polestar C3's page](https://github.com/BeauGiles/ha-polestar-c3/blob/main/docs/backends.md).

None of this is documented by Volvo. The code is the reference: `custom_components/volvo_au/volvo_api.py`.

## Finding the server

The integration asks `cnepmob.volvocars.com` which C3 server the account belongs to, and uses its answer. If that fails it uses `cepmobtoken.kr.prod.c3.volvocars.com`. Diagnostics show which one is in use.

## Services

| Service | What for |
| --- | --- |
| `services.vehiclestates.*` | Battery, availability, exterior, climate, odometer, health, air purification, fuel, engine remote start |
| `invocation.InvocationService` | Commands: lock, climate, windows, boot, horn and lights, sunroof, engine start |
| `chronos.services.v1.*` | Target SoC, amp limit, charge now, charge locations, climate timers, charging errors |
| `chronos.services.v2.GlobalChargeTimerService` | Charging schedule |
| `car_information.CarInformation` | The car's record: what it is and what it supports |
| `dtlinternet.DtlInternetService` | Parked location |
| `weather.WeatherService` | Weather at the car |
| `ota_mobcache.*` | Software updates: what is offered, schedule, install, cancel |
| `userServices.PrivacySettings` | Whether data sharing is on |
| `visualizationprovider.ImageUrlService` | Pictures of the car |
| `/car-information/car`, `/air-quality/…` | The car's record and outside air quality, as plain web requests |
| `tripmanager.*`, `/journallog-trip-api/…` | Driving journal |

## Fields worth knowing

- **12V battery level:** health field 49, a percentage. The JSON reply leaves it out, so the integration reads health a second time over raw gRPC. A car that doesn't send it isn't asked again until a restart. No car has been confirmed to send it.
- **Charging phases:** battery field 32. Newer replies name it `chargingPhases`; when a reply leaves it out or has an unknown value, it takes a request of its own.

## Replies

- A command is answered with a status. `command_refusal` and `chronos_refusal` in `volvo_api.py` list what each means, and which ones count as refused.
- Volvo's server answers a command with HTTP 200 even when the car is offline, so the integration checks first.
- Zeros are left out of a reply, so a missing number can mean 0.

## Where this comes from

Reading the Volvo Cars app 7.6.0 (November 2026) and replies from an XC40. Versions 7.7.1 and 7.7.2 (December 2026) added no new services.
