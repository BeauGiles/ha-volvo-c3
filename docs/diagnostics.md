# Diagnostics

Download diagnostics from **Settings → Devices & Services → Volvo C3 → ⋮ → Download diagnostics**, and attach it to an issue.

> [!TIP]
> Download it straight after something goes wrong, such as **In use** showing late. The event history shows what led up to it, with no need to turn on debug logging first. It starts empty after a restart or reload, so download before restarting.

## What it contains

| Part | What it shows |
| --- | --- |
| Event history | The last 24 hours of what the integration did, up to 5,000 lines: streams pushing changes, failing, closing early or coming back (routine reconnects every 2 minutes or so are left out), fields nobody has mapped yet appearing or changing, the car's usage mode as it changes, polls skipped after "too many requests", and poll interval changes. The same lines go to the debug log when debug logging is on. |
| Streams | For each stream: whether a connection is open, whether it has pushed a change (`pushes_updates`), whether it is a real stream (`proven`), and when it last delivered. Also why streams reconnect when they do. |
| Polling | How long ago each value was read and how often, and the requests made per API method since setup, with a daily rate after the first hour. |
| Not supported | The data sections, streams and commands the car has no data for or doesn't support. |
| Car record | The car's record from the server, with fields nobody has mapped yet. |
| Options | The options you have set. |

See [How updates work](how-updates-work.md) for what the streams and polls should be doing.

## What it leaves out

The VIN (replaced everywhere it appears), registration plate, location, the names and IDs of saved charge locations, sign-in tokens and keys, battery pack serial number and Plug & Charge ID. The car's visual id and picture links, which show how it was built (paint, wheels, trim), are kept. The event history holds no VIN, position or other identifiers.
