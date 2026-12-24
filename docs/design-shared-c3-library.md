# Proposal: a shared C3 library

Status: not started. Written 21 November 2026, shortened and brought up to date 25 December 2026.

Volvo C3 and [Polestar C3](https://github.com/BeauGiles/ha-polestar-c3) talk to the same backend, but each has its own copy of the code that does it. This proposes moving the shared part into one library.

## Why

- Most backend fixes are written twice, once per repo.
- What we know about the services is kept in two places and can drift apart. For now a parity check in CI compares the files that are copied between the two.
- Volvo's client, `volvo_api.py`, is one file of about 2,000 lines that mixes connection, sign-in, message building and services, which makes it hard to test.

## What could be shared

| Area | Shared? | Today |
| --- | --- | --- |
| Service names and messages | Yes | The same in both |
| Encoding and decoding messages | Yes | Written by hand in both; Polestar's is separate (`codec.py`, `wire.py`) |
| What a command's reply means | Yes | Worked out separately in each |
| Data models | Yes | Polestar has typed models; Volvo uses dicts |
| Stream pacing and polling rules | Yes | The same behaviour, written twice |
| Connection | Not at first | Volvo uses `httpx` and `aiohttp`; Polestar uses `grpclib` |
| Sign-in and app identity | No | Separate Volvo ID and Polestar ID systems |
| Driving journal, service plan | No | One brand only |

## Design

- **`c3-core`**: messages, models, service names, reply meanings and capability flags. It turns bytes into models and back, and never opens a connection itself.
- **One package per brand**: sign-in, connection and that brand's extras, with the same method names where both cars can do the same thing.
- **The two integrations** stay separate repos and keep their own entities, setup and translations. Neither changes its domain.

Start by copying the core into each integration with a script, as Polestar already does with its library (`scripts/sync_vendor.py`). Publishing it to PyPI can wait until it is stable.

## Steps

Each is a small pull request that leaves both integrations working.

1. Save real, anonymised replies from both cars as test files, including a refused command. The tests use made-up replies today.
2. Move Polestar's message code and the reply meanings into the core.
3. Move the service names and models.
4. Put Polestar's connection behind an interface.
5. Move Volvo over one service at a time: reads first, then settings, then commands.
6. Delete the duplicates.

It can stop after step 3 or 4 and still be worth doing.

## Risks

- **Faults the tests can't see.** Some code has never met a real reply, such as Volvo refusing a command. Step 1 is there for this.
- **One mistake breaks both integrations.** Copying the core in, and releasing one at a time, limits this.
- **Upstream fixes get harder to take**, as Polestar's library is a fork of [unofficial-polestar-api](https://github.com/kildahldev/unofficial-polestar-api).
