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
authenticated GET under the selected account with no paging or probe;
unused fields and raw errors must never reach a caller (spec 005 FR-002,
spec 005 FR-006, spec 005 FR-007).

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
  fallback on a direct UUID (spec 005 FR-001, spec 005 FR-002).
- Freeze the lookup clock. Mock unordered future, cutoff-equal, past,
  sent, cancelled, and failed rows, including omitted and null state
  timestamps, mixed UTC offsets, and two messages at the same instant.
  Expect only eligible IDs, sorted earliest first, with offset-aware
  times. Run twice with unchanged rows then once with a changed
  schedule (spec 005 FR-003, spec 005 FR-004).
- Exercise 200 with an empty array, a 200 with all rows ineligible, 404,
  and provider/transport/validation errors. Expect distinct found,
  not-found, and no-response error paths (spec 005 FR-005).
- Assert exact response keys and no synthetic sensitive sentinel in
  any logs, errors, diagnostics, or entity state with either contact
  setting. Verify zero schedule fetches during setup, idle, refresh
  and reload, and no write methods on invocation (spec 005 FR-006,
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
markers and run the full gates below. See [plan.md](plan.md) for commit
and phase exit criteria.

```shell
uv run pytest tests/
uv run ruff check custom_components/ tests/
uv run mypy
```
