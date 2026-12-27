<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Quickstart: Validate Scheduled Message Updates

This guide describes validation after implementation; the PLAN PR does not
add actions or tests. Use Python ≥3.14.2, `uv` and this repository's locked
dependencies. From the repository root:

```shell
uv sync --locked
uv run pytest tests/api/test_scheduled_messages.py tests/actions/test_get_scheduled_messages.py
uv run pytest tests/
uv run ruff check custom_components/ tests/
uv run mypy
```

The first command with pytest exercises the existing spec 005 contract.
Verify separately that the typed schedule row retains its validated zone
and that the public lookup still returns exactly its existing fields.
Use `uv run pytest -k 'scheduled_message or services_schema' tests/`
for targeted update, lookup, and service-registry coverage once the
new tests are present. Keep all transport mocked with `respx` as configured
by the project, and assert unexpected requests fail the test. Use
synthetic token(s), UUIDs, opaque IDs, fixed UTC clocks and two distinct
pending messages. Never use real accounts, reservations, guests or text.

## Service-to-provider scenarios

Invoke both actions through the Home Assistant test service registry.
Use the [contract](contracts/scheduled-message-updates.md) for field names
and safe outcomes, and the [data model](data-model.md) for time and state
invariants.

| Scenario | Expected evidence |
| --- | --- |
| One account, edit using a lookup ID with reserved characters and replacement text with intentional surrounding whitespace | Exactly one PATCH with a single, encoded ID segment and the original text; literal dot-only IDs are also safely encoded. A valid resolved echo confirms without returning data. In the fixture, send time and neighboring row are unchanged. |
| One account, reschedule a pending row from winter to summer in `America/New_York`, with HA in another zone | One scoped GET and one PATCH, original local minute on the wire. Verify the confirmed instant uses the summer offset and both prior message text and the neighboring row are unchanged. |
| Malformed grammar or values, including unknown fields, blank ID/text, non-UUID reservation, offset/seconds and impossible date | Reject before HTTP. Capture validation errors and logs; neither secret-looking input values nor arbitrary unknown keys are echoed. |
| Missing/duplicate exact row, wrong reservation, terminal/past-due row, missing/bad zone, mismatched offset, or literal `UTC` fallback | No PATCH. Only verified state produces the definitive non-editable outcome. Test zero-offset IANA data separately from literal `UTC`. |
| DST gap and fold, unrepresentable minute, exact-now/past input, or clock advances during preflight or token work | No PATCH. Cover the old schedule and new instant becoming due independently. |
| Multiple accounts, omitted/invalid/unloaded selection, single valid selection or no remaining entries | No remote work for unusable choices; otherwise only the selected account. Verify setup/reload/idle creates no feature traffic and unload removes actions after the last entry. |
| 400 vs 404, 401 vs 403, 429 with and without usable guidance | Distinct action errors; selected-only reauth for 401. Exercise preflight and PATCH status paths, exact wait/fallback bounds, no network in cooldown, no cross-account suppression, and one readmitted user call after expiry. |
| GET transport error or incomplete response vs PATCH timeout, redirect, 5xx, other 2xx or malformed confirmation | Preflight says no update submitted; dispatched cases are indeterminate, with no follow-up or replay. Include valid 200 with missing/wrong ID, missing metadata, absent/null/different edit echo, different reschedule instant or conflicting zone. |
| Echoes and provider errors containing synthetic secrets | Assert errors (including exception context), integration logs, response, diagnostics and entity state omit all injected text, credentials and raw provider details; inspect internal failure context only for template/status/redaction. |

After implementation CI is green, give five automation authors only the
action help and a prepared synthetic lookup. Verify at least four can
perform each action correctly on the first attempt within two minutes,
including choosing reservation-local time (spec 006 SC-003).

## Implementation checkpoints

For each implementation slice (common boundary/lifecycle, edit and
reschedule), add tests first in a test-only commit using strict,
reasoned `xfail(raises=...)`. Run `uv run pytest --runxfail` scoped to the
new node IDs and verify the intended failure, then run normal tests
and static gates. Push the red checkpoint as the implementation PR
head and record the actual CI run/check URLs and its exact commit SHA;
wait for green required checks before advancing. Do not combine
checkpoints in one push or count local results as CI.

In the green commit remove the new markers and deferred test-only
import ignores, rerun those nodes and full local gates, then push and
wait for real green CI on that exact head. Keep any task-tracking
updates separate, verify coverage and all required checks on the final
head, and complete review before merging.
