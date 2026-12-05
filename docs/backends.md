# Backends: C3, and why there's no PCCS for Volvo

This integration speaks **C3**, Volvo Cars' connected-car platform. Volvo uses C3 for its entire fleet — there is no second backend. This note records that finding and explains **PCCS**, the separate backend that exists only on the Polestar side, for context (and because the [shared-C3 library design](design-shared-c3-library.md) spans both brands).

> **Source:** static analysis of the Volvo Cars app (onCall 7.6.0) and, for comparison, the Polestar app (5.16.0) — string tables, SwiftProtobuf reflection metadata, and the gRPC service paths both apps embed. Not from live captures. Service paths and host names are verbatim.

## Volvo is C3-only

Everything in the Volvo Cars app points to a single backend:

- **Discovery:** `cnepmob.volvocars.com` (content type `application/volvo.cloud.cnepmob.v2+json`) returns the per-car gRPC endpoint (`grpcHost`/`grpcPort`) at runtime.
- **gRPC hosts:** C3 hosts such as `cepotel.eu.prod.c3.volvocars.com` (`…c3.volvocars.com`).
- **Services:** `invocation.*`, `car_information.*`, `services.vehiclestates.*`, `chronos.services.v1/v2.*`, `dtlinternet.*`, `weather.*`, `ota_mobcache.*` — the same package paths this integration already uses.
- **No backend selector.** The app has no `remoteControlType` / platform enum — there's only one backend, so there's nothing to route between.
- **No PCCS anywhere.** The strings `pccs` and `plstr.io` do not appear in the binary at all.
- **Newest EVs included.** `EX30` and `EX90` are supported models reached over the same C3 discovery. (`EX60` isn't referenced in 7.6.0 — it hadn't shipped. The EX30 additionally has a separate companion "EX30 app" for some features, but its remote commands still run over C3.)

So for a Volvo integration there is no backend ambiguity: all cars are C3.

## What PCCS is (Polestar only)

Polestar runs **two** backends. C3 is the one shared with Volvo; **PCCS** (Polestar Cloud Connectivity Service) is Polestar's own newer platform, on a different domain (`plstr.io`). Volvo has no equivalent in its app.

| | **C3** (this integration) | **PCCS** (Polestar only) |
|---|---|---|
| Owner | Shared Volvo/Polestar platform | Polestar-only |
| Discovery | `cnepmob.volvocars.com` → runtime gRPC host | Static `api.pccs-prod.plstr.io` |
| gRPC packages | `invocation.*`, `car_information.*`, `chronos.services.v1/v2.*`, `services.vehiclestates.*` | the same services under `pccs.*` with a `.v1`/`.v2` segment |
| Auth | Volvo ID / Polestar ID OAuth, DPoP | Polestar ID, DPoP |

The two expose the **same logical services** with identical message shapes; only the package path differs (e.g. `/invocation.InvocationService` vs `/pccs.invocation.v1.InvocationService`). On the Polestar side a car is routed to one backend **per VIN** by a server-set `remoteControlType` (`classic` / `icup` / `huanfu` / `pccs` / …); only `pccs` goes to PCCS, everything else to C3. The Polestar fork [ha-polestar-c3](https://github.com/BeauGiles/ha-polestar-c3) removed the PCCS profile and targets C3 only — see its `docs/backends.md`.

## What this means for this integration

- No PCCS work is needed: Volvo cars are entirely on C3.
- The C3 service paths, codec and status handling here are the same ones the Polestar C3 fork uses, which is the basis for the [shared-C3 library](design-shared-c3-library.md).
- Side note useful for both repos: the Volvo app carries `invocation.ManualBatteryPreconditioningStart/Stop` on **C3**, confirming manual battery preconditioning is a C3 invocation command, not PCCS-only.
