<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Quickstart: Validate Scheduled Message Lookup

Run these scenarios once the feature tests exist. Use Python 3.14 and
`uv` from the repository root. All fixtures are synthetic; the test suite
must mock Hospitable HTTP with `respx`. No live HA instance, PAT,
reservation, or guest payload is required.

```shell
uv sync --locked
```

## Client Contract

```shell
uv run pytest tests/api/test_scheduled_messages.py -v
```

Expect valid envelope/time/state decoding and typed errors for transport,
auth, rate limit, malformed rows or envelope, and evidence of incomplete
results (spec 005 FR-003, spec 005 FR-004, spec 005 FR-005). Verify one
authenticated GET per admitted invocation under the selected account
with no replay, paging, or probe. Assert a safe template, status when
available, and redacted excerpt (or fixed `[redacted]`) at the typed
client boundary; inject synthetic sentinels in HTTP 400 and malformed
responses and verify no raw detail or exception chain escapes.
With fixed time and jitter, exercise valid documented retry/reset
metadata, missing and malformed headers, uncapped valid upstream waits,
and capped fallback escalation. Verify immediate guidance with zero HTTP
during cooldown, admission of a new explicit call after expiry, and
independence of a second loaded entry (spec 005 FR-002, spec 005 FR-006,
spec 005 FR-007).

## Action End to End (Mocked HTTP)

```shell
uv run pytest tests/actions/test_get_scheduled_messages.py -v
```

- Run through the real HA service bus. Verify action help and response
  variable handling, address the same reservation by UUID and sensor,
  and exercise single/multiple accounts, cross-account targets, and
  invalid calls (including confirmation codes in either target path and
  a same-account task sensor with `reservation_id`). Confirm no endpoint
  hit on validation errors and no
  fallback on a direct UUID. Check zero-loaded resolver rejection
  separately from last-entry unload: assert service removal on unload
  and no scheduled HTTP on a subsequent call (spec 005 FR-001,
  spec 005 FR-002).
- Freeze the lookup clock. Mock unordered future, cutoff-equal, past,
  sent, cancelled, and failed rows, including omitted and null state
  timestamps, mixed UTC offsets, and two messages at the same instant.
  Expect only eligible IDs, sorted earliest first, with offset-aware
  times. Run twice with unchanged rows then once with a changed
  schedule (spec 005 FR-003, spec 005 FR-004).
- Exercise 200 with an empty array, a 200 with all rows ineligible, 404,
  and provider/transport/validation errors. Expect distinct found,
  not-found, and no-response error paths. With two loaded entries,
  force a 401 on the explicitly selected account; assert a single GET
  with its credential, reauth for that entry alone, and no fallback or
  replay. Assert a 403 does not start reauth. Check safe 429 guidance on
  the upstream failure and on local rejection (spec 005 FR-005).
- Assert exact response keys and no synthetic sensitive sentinel in
  any logs, errors (including exception chains and tracebacks),
  diagnostics, or entity state with either contact setting. Include
  HTTP 400 and malformed responses; action errors must not expose even
  the typed client's redacted excerpt. Verify zero scheduled fetches
  during setup, idle, refresh and reload, and no writes (spec 005 FR-006,
  spec 005 FR-007).

See the [contract](contracts/scheduled-messages.md) for exact keys and
outcomes. After feature validation is green, use a mocked schedule for
the usability check in [spec 005 SC-003](spec.md#measurable-outcomes):
give five automation authors only the action help and a synthetic UUID;
at least four must find the next send time or identify an empty schedule
in under two minutes.

## Red/Green Checkpoints

For each slice, run `uv run pytest --runxfail` with only the new node IDs
to verify the intended red failures. Then run the normal suite with the
strict expected-failure markers. In green, rerun those nodes without
markers and run the full gates below. Push each named checkpoint
separately and verify green checks at its exact implementation PR head
before advancing. See [tasks.md](tasks.md#redgreen-and-ci-protocol)
for the push, evidence, and final checkbox protocol.

```shell
uv run pytest tests/
uv run ruff check custom_components/ tests/
uv run mypy
```
