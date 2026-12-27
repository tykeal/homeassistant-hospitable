<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Tasks: Scheduled Message Updates

**Inputs**: [spec](spec.md), [plan](plan.md), [research](research.md),
[data model](data-model.md), [contract](contracts/scheduled-message-updates.md),
[quickstart](quickstart.md). References #219 and #218.

**Tests**: Mandatory under constitution Principles I, IX and XII. Use
Python ≥3.14.2, `uv`, `pytest-homeassistant`, and `respx` with the
configured `-p no:respx`. No live provider tests. In production use
`httpx2`, `probatio`, and the existing PAT abstraction. No new dependencies.

## Verified starting seams

- `custom_components/hospitable/api/client.py`: GET-only
  `HospitableApiClient.get_scheduled_messages(self, reservation_uuid: str)
  -> tuple[ScheduledMessage, ...]` delegates to
  `ScheduledMessageLookup.get(reservation_uuid, request)`; `_request_schedule`
  is a single GET with redirects disabled. `ScheduledMessageLookup` currently
  owns a monotonic deadline and fallback streak. `_parse_row(row: object)
  -> ScheduledMessage` validates but discards the zone. Preserve strict
  completeness checks, pending semantics and the public lookup projection.
- `custom_components/hospitable/api/write_client.py`: the action-only
  `HospitableWriteClient._post(self, path: str, *, json: dict[str, Any])
  -> WriteResult` is tolerant of empty bodies for immediate sends and can
  attach raw context. Do not route PATCH through it or the normal GET retry
  loop. Reuse `api/auth.py`'s `build_auth_headers(provider: TokenProvider)`.
- `custom_components/hospitable/actions/__init__.py`: `ServiceDefinition`,
  `SERVICE_DEFINITIONS`, and `_bind(handler)` currently type handlers as
  returning `ServiceResponse`. Widen to include `None`; leave existing
  action schemas and `SupportsResponse.ONLY` rows unchanged.
  `async_setup_services(hass)` and
  `async_unload_services(hass, *, unloading_entry_id)` already govern
  availability from `__init__.py`'s entry setup/unload.
- `custom_components/hospitable/actions/helpers.py`:
  `resolve_config_entry(hass, config_entry_id)` currently interpolates an
  invalid selection, and `read_client(hass, entry)` can fall back to a new
  client. Use loaded-entry selection with non-echoing errors and require the
  selected runtime for updates; never reconstruct or switch entries during a
  call. `actions/schemas.py` provides `is_reservation_uuid(value)`;
  do not reuse the lookup's sensor alternative for reschedule.
- `custom_components/hospitable/actions/response.py`:
  `project_scheduled_messages(reservation_uuid, messages)` exposes no zone.
  The `rate_limit.py` send quotas and `services/timezones.py` HA/property
  display-zone fallback are not authoritative for these actions.

## Checkpoint protocol (implementation PR only)

For each red headed group, use one **tests-only** signed, DCO/attributed
commit; mark each new expected failure explicitly with
`@pytest.mark.xfail(raises=..., reason="...", strict=True)` and include
the task or spec 006 citation. Run `uv run pytest --runxfail` against
the new node IDs and inspect each traceback for the intended missing
behavior before running ordinary pytest. Defer missing imports into
test bodies with precisely scoped test-only ignores, not collection
failures, `importorskip`, or unpinned exceptions. Green commits implement
the group and remove its markers and now-unneeded ignores in the same
commit; rerun those nodes without XFAIL. Do not mark passing regressions
XFAIL. Run full pytest, Ruff, mypy, coverage and hooks for each checkpoint.

Push **each checkpoint separately**. Open the implementation PR
**at client red**, not after client green. Keep that one PR throughout;
each checkpoint is a separate commit pushed as its new head.
On each push verify that local
`git rev-parse HEAD`, the remote branch ref and PR `headRefOid` agree
and record the SHA. Query the active rules with
`gh api repos/tykeal/homeassistant-hospitable/rules/branches/main`;
use `gh pr checks <PR> --required --watch` plus the exact commit's
`check-runs` and `status` API results to reconcile names, app IDs,
and conclusions for every required context. For PR workflows using a
synthetic merge commit, verify the run is attached to this PR and head
and checks this head's merge ref; don't accept results from a prior
push. Save actual run/check URLs, SHA and outcome in the PR checkpoint
log before starting the next group. At generation, required contexts
include DCO, pre-commit.ci, Autolabel PR, both CodeQL contexts, Generate
SBOM, Grype Audit SBOM, Python Audit and Tests (3.14), Semantic Pull
Request, Hassfest, HACS, mypy and aislop, and Release Notes. Re-query
rather than trusting this snapshot. Missing, pending or failed required
checks block advancement; don't count local results, a stale pass, or
a skipped job as evidence of green. Keep existing coverage intact.

<!-- Keep each executable checklist item on one line for task parsing. -->
<!-- markdownlint-disable MD013 -->

## Phase 1: Setup

- [X] T001 Create a fresh implementation branch in a repo-namespaced sibling worktree from latest `origin/main` after the TASKS merge, without updating the primary local `main` or using the Drafter worktree; verify the above seams and gates against `AGENTS.md`, `.specify/memory/constitution.md` and `.github/workflows/build-test.yaml`.
- [X] T002 Run `uv sync --locked` and capture the unmodified lookup baseline using `tests/api/test_scheduled_messages.py` and `tests/actions/test_get_scheduled_messages.py`; use synthetic fixtures and fail on any unexpected provider request. Confirm the configured pytest/respx, mypy and coverage behavior in `pyproject.toml`.

## Phase 2: Foundational — isolated client and admission

**Independent test**: Exercise both typed PATCH variants and scoped preflight
directly with mocked transport and clocks, without registering either HA
action. Verify exact wire traffic, confirmed versus typed failure outcomes,
entry-local cooldown and unchanged public spec 005 lookup.

### Client red — tests only

- [X] T003 [P] In `tests/api/test_scheduled_message_updates.py`, test one authenticated `PATCH /v2/scheduled-messages/{id}` per variant, exactly `message` or `scheduled_for`, no `send_now`, with untouched text/wall time. Assert the actual raw path encodes UTF-8 once as one segment for slash, backslash, `%`, `%2F`-like input, `?`, `#`, whitespace, Unicode and dot-only `.`/`..`; no redirect, retry, discovery or alternate route (spec 006 FR-002, spec 006 FR-003, spec 006 FR-005, spec 006 FR-011).
- [X] T004 [P] In `tests/api/test_scheduled_message_update_outcomes.py`, cover strict pending 200 metadata and confirmation mismatches (ID, timestamp validity/future, zone, failed/terminal state; absent/null/transformed edit echo; reschedule instant mismatch, zone-key mismatch, and equivalent instant with another valid offset). Distinguish 400, 404, 401, scope and generic 403, 429, preflight failure, and post-dispatch transport/5xx/redirect/unexpected 2xx/invalid envelope; assert no replay or readback, only safe template/status/constant body context, and no raw exception chain. Capture HTTP INFO/DEBUG plus integration logs for real mocked GET and PATCH URLs, auth, bodies, headers, exceptions and unrelated clients (spec 006 FR-008 through spec 006 FR-012).
- [X] T005 [P] In `tests/api/test_schedule_cooldown.py`, freeze time and jitter; cover 429 on GET/PATCH, Retry-After seconds/date precedence, usable epoch reset, unusable/nonfinite/expired hints, bounded upper-half jitter with a 300-second cap, ceil guidance, monotonic non-shortening deadlines, isolation, blocked zero-HTTP calls, re-admission after expiry, no sleep/replay, and valid terminal operation reset but no intermediate-preflight reset. Cover new cooldown during awaits and admission at both transports (spec 006 FR-009, spec 006 FR-011).
- [X] T006 [P] In `tests/api/test_scheduled_messages.py`, assert the typed row retains IANA `timezone`; cover update-only preflight's single complete reservation GET and rejection of malformed/partial responses (including provider pagination hints) without following links. Keep existing public lookup contract tests passing (spec 006 FR-007).
- [X] T007 Run client red validation for `tests/api/test_scheduled_message_updates.py`, `tests/api/test_scheduled_message_update_outcomes.py`, `tests/api/test_schedule_cooldown.py` and new nodes in `tests/api/test_scheduled_messages.py`; commit tests only, push and **open the implementation PR at this SHA**. Record green required CI for client red before touching green work.

### Client green — implementation

- [X] T008 Implement transient `ScheduleCooldown` in `custom_components/hospitable/api/scheduled_messages.py`, reusable from the selected runtime's schedule client across update legs; use `custom_components/hospitable/api/retry.py`'s backoff and the existing reset-header convention from `custom_components/hospitable/rate_limit.py`, not send quotas. Recheck admission immediately before dispatch after awaited token/zone work; record 429 from either leg without retaining headers or payload; handle lookup's existing behavior separately from an intermediate update preflight (spec 006 FR-009, spec 006 FR-011).
- [X] T009 Extend `ScheduledMessage` and `_parse_row` in `custom_components/hospitable/api/scheduled_messages.py` to retain validated `timezone`; adapt `custom_components/hospitable/api/client.py`'s one-shot schedule path for update preflight. Use the same strict complete-array decoder, no paging or redirects, off-loop IANA work, and no public change to `custom_components/hospitable/actions/response.py` or the spec 005 action contract (spec 006 FR-007).
- [X] T010 Add distinctly typed pre-dispatch/preflight and indeterminate outcomes where needed in `custom_components/hospitable/api/exceptions.py`. In `custom_components/hospitable/api/write_client.py`, implement action-only typed edit and reschedule methods taking the opaque ID separately; time confirmation gets the private verified zone and requested UTC instant. Encode one URI segment (explicitly encode dot-only IDs); validate one-field payloads, use existing PAT headers, one dispatch with redirects and retry disabled, and never reuse tolerant POST parsing (spec 006 FR-002, spec 006 FR-003, spec 006 FR-005, spec 006 FR-008 through spec 006 FR-011).
- [X] T011 In `custom_components/hospitable/api/scheduled_message_updates.py`, decode only a 200 object with `data` confirming exact ID, valid future offset-aware time, usable IANA zone and pending state. Require exact unmodified text echo for edit; verify UTC instant and exact preflight zone key for reschedule without consulting text. Discard provider values, return only completion, and classify unknown dispatched outcomes as indeterminate, not no-write. Add operation-scoped HTTP log suppression or redaction for update GET and PATCH (including lower transport paths that emit sensitive values); leave unrelated clients/log levels intact and sanitize exceptions before they leave the transport boundary (spec 006 FR-010 through spec 006 FR-012).
- [X] T012 Remove client red markers/temporary ignores in `tests/api/test_scheduled_message_updates.py`, `tests/api/test_scheduled_message_update_outcomes.py`, `tests/api/test_schedule_cooldown.py` and `tests/api/test_scheduled_messages.py`; verify the existing `tests/actions/test_get_scheduled_messages.py` regression and full gates, commit green, push and verify client green required CI before US1.

## Phase 3: US1 — Correct scheduled message text (P1)

**Goal**: Edit one existing message's text without rescheduling, dispatching
or touching another message. **Independent test**: Use only lookup and edit
through the HA service registry against a two-row synthetic provider. Assert
one PATCH, byte-for-byte equivalent input text after JSON decoding, unchanged
send instant and neighboring row, and no response data.

### Edit red — tests only

- [X] T013 [P] [US1] In `tests/actions/test_edit_scheduled_message.py`, cover the two-row synthetic provider, opaque ID/original text, no preflight, rejected missing/blank/wrong types and extra keys (including time, reservation and `send_now`), definite 400/404 guidance without guessing terminal state, 401 selected-only vs 403 no reauth, cooldown and indeterminate results with one or zero PATCH as appropriate. Assert edit metadata explains lookup-ID/account use and no immediate send (spec 006 FR-001, spec 006 FR-002, spec 006 FR-004, spec 006 FR-005, spec 006 FR-008 through spec 006 FR-013).
- [X] T014 [P] [US1] In `tests/actions/test_scheduled_message_update_lifecycle.py`, exercise implicit sole entry, explicit selection with two different synthetic PATs, ambiguous/invalid/unloaded/no-runtime entries, one entry unloading while another remains, reloading and last unload. Assert no feature reads or writes at setup/reload/idle, no fallback, `SupportsResponse.NONE`, and no ongoing work or retained cooldown on unload (spec 006 FR-001, spec 006 FR-004, spec 006 FR-009, spec 006 FR-011).
- [X] T015 [P] [US1] In `tests/actions/test_scheduled_message_update_privacy.py`, inject synthetic text, guest identifiers, PATs, encoded IDs, arbitrary extra keys and provider content; assert action data/errors (including `__context__` and `__cause__`), integration and HTTP logs, diagnostics and entity state expose none. Assert no persisted schedule/update data, and exercise failed selection and validation before HTTP (spec 006 FR-005, spec 006 FR-012).
- [X] T016 [US1] Validate red nodes in `tests/actions/test_edit_scheduled_message.py`, `tests/actions/test_scheduled_message_update_lifecycle.py` and `tests/actions/test_scheduled_message_update_privacy.py`; commit tests only, push and verify exact-head required CI before edit green.

### Edit green — implementation

- [X] T017 [US1] Add the action-only client binding and loaded-runtime checks in `custom_components/hospitable/actions/helpers.py` and `custom_components/hospitable/__init__.py`, sharing cooldown via the selected entry for its load lifetime. Reuse established account selection without interpolating invalid values; recheck the same loaded runtime across awaits, reject unavailable runtime, and never enable write capability in polling/coordinators (spec 006 FR-004, spec 006 FR-009, spec 006 FR-011, spec 006 FR-012).
- [X] T018 [P] [US1] Define the strict edit input boundary in `custom_components/hospitable/actions/schemas.py`: allow only ID, text and optional account; reject blanks/non-strings/unknown keys before remote work without echoing values or keys; preserve supplied strings. Use a validation path that also sanitizes HA's schema errors (spec 006 FR-002, spec 006 FR-005, spec 006 FR-012).
- [X] T019 [US1] Implement `async_handle_edit_scheduled_message(hass, call) -> None` and reusable safe update error handling in `custom_components/hospitable/actions/edit_scheduled_message.py` and `custom_components/hospitable/actions/scheduled_message_update_errors.py`. Map typed outcomes to fixed actionable HA errors, reauth only the selected entry on 401, distinguish definite rejections from unconfirmed writes, and raise outside raw exception context (spec 006 FR-001, spec 006 FR-008 through spec 006 FR-012).
- [X] T020 [US1] Widen the handler/bound handler types and register edit with `SupportsResponse.NONE` in `custom_components/hospitable/actions/__init__.py`; add its account and lookup-ID field help in `custom_components/hospitable/services.yaml`, `custom_components/hospitable/strings.json` and `custom_components/hospitable/translations/en.json`. Explain edit-only and no immediate send; leave lookup and other response-only actions unchanged (spec 006 FR-001, spec 006 FR-004, spec 006 FR-013).
- [X] T021 [US1] Remove edit red markers/temporary ignores in `tests/actions/test_edit_scheduled_message.py`, `tests/actions/test_scheduled_message_update_lifecycle.py` and `tests/actions/test_scheduled_message_update_privacy.py`; run independent edit acceptance plus `tests/actions/test_registration.py`, `tests/actions/test_services_schema.py`, `tests/test_no_writes.py` and full gates. Commit green, push and verify required CI before US2.

## Phase 4: US2 — Change the scheduled send time (P2)

**Goal**: Change the pending message's reservation-local send minute without
using edit. **Independent test**: Using just lookup and reschedule, move a
winter message into summer in `America/New_York` with HA configured elsewhere.
Verify the intended summer instant, unchanged text and neighboring row, and
exactly one selected-account GET and one PATCH.

### Reschedule red — tests only

- [X] T022 [P] [US2] In `tests/actions/test_reschedule_scheduled_message.py`, drive the real service registry and mock both transport legs. Cover the two-row summer move, exact reservation/ID and same-account auth, typed GET no-update vs mismatched PATCH indeterminate, duplicate/missing/cross-reservation rows, sent/cancelled/failed/past-due rows, unavailable or incomplete preflight, cooldown introduced between legs, selected-only 401 on either leg vs 403, no fallback or replay and two-action lifecycle/idle privacy. Reject text, `send_now`, timezone override, sensor target, invalid UUID and other extra fields before any HTTP. Assert action help covers lookup IDs, reservation-local minutes, DST and no immediate send (spec 006 FR-001, spec 006 FR-003 through spec 006 FR-013).
- [X] T023 [P] [US2] In `tests/actions/test_scheduled_message_time.py`, test ASCII full-match minute grammar and calendar validity, no offset/seconds/extra whitespace, unusable or missing zone, old offset contradiction, unverified literal `UTC` vs valid distinct zero-offset IANA data, DST gap and fold, overflow or unrepresentable values, exact-now/past and independent old/new instant expiry after awaited preflight or token work. Assert grammar failures before any GET, all invalid cases before PATCH, and no HA timezone or prior-offset inference (spec 006 FR-006 through spec 006 FR-008).
- [X] T024 [US2] Validate scoped red nodes in `tests/actions/test_reschedule_scheduled_message.py` and `tests/actions/test_scheduled_message_time.py`; commit tests only, push and verify exact-head required CI before reschedule green.

### Reschedule green — implementation

- [X] T025 [US2] Add `custom_components/hospitable/actions/scheduled_message_time.py` for strict local minute parsing and verified target construction. Match exactly one pending row in the complete reservation schedule, reject raw `UTC` and inconsistent old offset evidence, load `ZoneInfo` via the HA executor, and round-trip both folds through UTC, deduplicating by instant. Reject gaps, repetitions, overflow and nonfuture times without guessing; retain the original wire minute and verified zone/instants only for this call (spec 006 FR-006 through spec 006 FR-008).
- [X] T026 [US2] In `custom_components/hospitable/actions/schemas.py`, add a non-echoing strict reschedule schema for `scheduled_message_id`, `reservation_uuid`, `new_send_time` and optional `config_entry_id`; reuse UUID validation but no sensor resolution. Call T025's time grammar boundary before remote work and reject text or arbitrary extras with safe guidance (spec 006 FR-003 through spec 006 FR-006, spec 006 FR-012).
- [X] T027 [US2] In `custom_components/hospitable/actions/reschedule_scheduled_message.py`, implement a no-response handler using one complete, selected-reservation preflight and a single time-only PATCH. Pass the verified zone and UTC instant to confirmation, recheck both old and requested UTC instants, runtime and cooldown at final non-awaiting admission after auth/timezone work, and preserve the provider's authority in the race after preflight. Translate all preflight failures as no update submitted; no extra verification reads (spec 006 FR-003, spec 006 FR-006 through spec 006 FR-012).
- [X] T028 [US2] Register reschedule with `SupportsResponse.NONE` in `custom_components/hospitable/actions/__init__.py`; add account, same-lookup IDs, reservation-local minute, DST ambiguity and no-immediate-send help to `custom_components/hospitable/services.yaml`, `custom_components/hospitable/strings.json` and `custom_components/hospitable/translations/en.json` (spec 006 FR-001, spec 006 FR-003, spec 006 FR-013).
- [X] T029 [US2] Remove reschedule red markers/temporary ignores in `tests/actions/test_reschedule_scheduled_message.py` and `tests/actions/test_scheduled_message_time.py`; run independent reschedule acceptance and both lookup regression suites, `tests/actions/test_localisation.py`, `tests/test_write_isolation.py` and full gates. Commit green, push and verify exact-head required CI before polish.

## Final Phase: Polish & cross-cutting verification

- [X] T030 [P] Add synthetic lookup-to-edit and lookup-to-reschedule examples to `README.md`, with same-account guidance, no `response_variable` for updates, unchanged other field, minute/DST/UTC limitation and what to do after an indeterminate outcome. Leave the public lookup documentation unchanged (spec 006 FR-001, spec 006 FR-010, spec 006 FR-013).
- [X] T031 [P] Run `uv run reno new scheduled-message-updates` and fill the generated `releasenotes/notes/scheduled-message-updates-*.yaml` (record the actual generated path in the PR); note the two independent actions, PAT support on the published contract, verified reservation-local time and no immediate send. Run `uv run reno lint`; no tag, release, or Drafter changes (spec 006 FR-001, spec 006 FR-013).
- [X] T032 Commit user help and release note as a docs commit separate from tracking. Run the synthetic matrix in `specs/006-scheduled-message-updates/quickstart.md` for spec 006 SC-001, spec 006 SC-002 and spec 006 SC-004; inspect exact wire counts and the existing public lookup outputs. Push this head and record exact-head green required CI before manual/synthetic usability evaluation.
- [ ] T033 After green implementation CI, run the human-only synthetic usability protocol in `specs/006-scheduled-message-updates/quickstart.md`: five HA automation authors, at least four correct first attempts per action within two minutes each. Record actual counts and times in the PR without participant or guest details. If participants are unavailable, record **spec 006 SC-003 unverified** with the reason; don't assume a pass or substitute automated checks.
- [ ] T034 Mark only verified work in `specs/006-scheduled-message-updates/tasks.md` in a separate signed, DCO/attributed checkbox-only commit, never bundled with code or user docs. Push, verify exact-head required CI and coverage, complete Copilot review and resolve or document thread dispositions before merge. Repeat exact-head checks and review after any new commit; apply the red/green protocol for behavioral corrections.

<!-- markdownlint-enable MD013 -->

## Dependencies & parallel work

```text
Setup → Client red CI → Client green CI → US1 red CI → US1 green CI
      → US2 red CI → US2 green CI → Docs/synthetic CI → SC-003 evidence
      → Checkbox-only head CI and final review
```

The CI order is intentional. US2 depends on the common client, account
binding and registry infrastructure already in place by US1 green, not on
invoking the edit action. End the client phase before building any HA
handler. Keep each slice's tests and production changes on separate PR
head commits of the same implementation PR even when parallel drafting
is possible.

- Client red: T003–T006 use disjoint test files. Merge their work into
  the same red commit before checking T007.
- US1 example: T013–T015 can be written concurrently before T016;
  T017 and T018 touch different files before T019 integrates them.
- US2 example: T022 and T023 split registry/transport and wall-clock
  cases and can be written concurrently before T024.
- Polish: T030 and T031 touch separate files; validate both before T032.

## Requirement traceability

| Requirement | Tasks |
| --- | --- |
| spec 006 FR-001 | T013–T014, T019–T022, T028, T030–T031 |
| spec 006 FR-002 | T003, T010, T013, T018 |
| spec 006 FR-003 | T003, T010, T022, T026–T028 |
| spec 006 FR-004 | T013–T014, T017, T020, T022, T026 |
| spec 006 FR-005 | T003, T010, T013, T015, T018, T022, T026 |
| spec 006 FR-006 | T022–T023, T025–T027 |
| spec 006 FR-007 | T006, T009, T022–T023, T025, T027, T029 |
| spec 006 FR-008 | T004, T010, T013, T019, T022–T023, T025, T027 |
| spec 006 FR-009 | T004–T005, T008–T010, T013–T014, T017, T019, T022, T027 |
| spec 006 FR-010 | T004, T010–T011, T013, T019, T022, T027, T030 |
| spec 006 FR-011 | T003–T005, T008–T011, T013–T014, T017, T019, T022, T027 |
| spec 006 FR-012 | T004, T011, T013, T015, T017–T019, T022, T026–T027 |
| spec 006 FR-013 | T013, T020, T022, T028, T030–T031 |

## Implementation strategy

Prove the client against synthetic transport first, then demonstrate
**US1 (text edit)** as the MVP without reschedule. US2 adds independently
verifiable time handling. The complete feature still requires both stories,
user help, the release note and final required checks. Record unavailable
human validation honestly. Do not change the public spec 005 lookup,
perform live provider validation, or include unrelated Drafter work.
