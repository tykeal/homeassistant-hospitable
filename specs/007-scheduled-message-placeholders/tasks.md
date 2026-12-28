<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Tasks: Scheduled Message Placeholders

**Input**: [Spec](spec.md), [plan](plan.md), [research](research.md),
[data model](data-model.md),
[action contract](contracts/scheduled-message-placeholders.md), and
[quickstart](quickstart.md). Tracks #232; spec #233 and plan #234 are merged.
Paths are relative to the repository root. Story labels retain spec priorities;
execution follows the plan's A → B → C → D gates, not priority order.

## Checkpoint protocol

- For every behavioral slice below, write the specified tests first. Include
  only genuinely failing new tests in the red commit, each with
  `xfail(raises=..., reason="...", strict=True)` and the missing behavior and
  task/requirement in the reason. Keep existing passing controls active and
  unchanged on red; put any new already-passing controls in a separate
  tests-only, non-XFAIL commit before that red checkpoint. Defer missing
  production imports to the test body with temporary test-only mypy ignores.
  No `importorskip` or production ignores. Run
  `uv run pytest --runxfail <new red node IDs>` and inspect each traceback for
  the intended failure, not a typo, fixture, or collection failure. Run the
  normal full suite and hooks; no XPASS.
- Commit tests only and push that red commit **alone**. For A1, open the
  implementation PR against `main` with that red commit as its head. For later
  slices, push to the same PR. Wait for full CI on that exact head. Then commit
  the minimum implementation, removing satisfied XFAILs and temporary ignores,
  push the green commit separately, and wait for full CI again. Push the
  T023 passing-controls commit alone and require full CI on its exact head
  before C2b red. Do not batch checkpoint pushes with each other or with
  bookkeeping. Every checkpoint runs `uv run pytest tests/` and
  `uv run ruff check custom_components/ tests/`,
  `uv run mypy` and the configured pre-commit hooks locally. Maintain coverage,
  typing, 100% docstrings, and SPDX. Sign commits with the configured identity,
  DCO and accurate co-author trailer.
- Capture `git rev-parse HEAD`, compare to `gh pr view <PR> --json headRefOid`,
  and use `gh pr checks <PR> --watch` plus the check/run details to verify full
  CI belongs to that SHA. For merge-ref jobs, verify the run belongs to that PR
  head, not merely the same branch or PR number. Require Build/Test, Validate
  (Hassfest/HACS), CodeQL, Semantic Pull Request, pre-commit.ci, mypy/aislop,
  applicable release-note validation and all current required gates. If the head
  changes, revalidate. Record checkpoint SHAs and local/CI evidence in the PR.
  On each PR creation run the mandatory review loop below. If findings require
  changes, push the fixes, resolve addressed threads and rerun the review until
  clean. Do not request redundant reviews merely because a checkpoint was
  pushed. No manual/exploratory testing before green CI.

```bash
gh copilot-review --wait --wait-timeout 20min "$PR"
```

## Phase 1: Setup

- [X] T001 Run `uv sync --locked` and the full test/lint/type/hook suite
  configured in `pyproject.toml` and `.pre-commit-config.yaml`. Establish
  baseline coverage; retain Python 3.14, pytest-homeassistant with
  `-p no:respx`, httpx2 and probatio. Do not change dependencies or minimum HA.
- [X] T002 Confirm mocked schedule fixtures and loaded-entry factories in
  `tests/actions/conftest.py`, endpoints in
  `custom_components/hospitable/api/const.py`, and CI jobs in
  `.github/workflows/build-test.yaml`. Use synthetic data, separate UTC and
  monotonic clocks and strict respx routing that never contacts Hospitable.

**Exit**: Baseline and fixtures understood; no new lifecycle, storage, or
dependency setup. PM accepts the documented residual concurrent-overwrite risk.

## Phase 2 / A: Foundational client first

**Goal**: Prove typed evidence, account-scoped transport and confirmation
through the real mocked HTTP boundary before changing HA actions
(spec 007 FR-002, FR-006, FR-009–FR-012).

### A1: Complete schedule evidence

- [X] T003 [P] Red: In `tests/api/test_scheduled_message_placeholder_reads.py`,
  exercise standalone and private GETs: exact reservation path and selected
  token, one request, no redirects/continuation, scoped 404, non-200/invalid
  envelope, partial status/range, next links, truncation, inconsistent
  pagination flags/counters and malformed metadata even on terminal rows.
- [X] T004 [P] Red: In `tests/api/test_scheduled_message_placeholder_rows.py`,
  prove legacy rows ignore body data; body-aware rows distinguish exact
  empty/whitespace/other text, null/absent and malformed type, and retain all
  rows including terminal duplicates. Test opaque nonblank UTF-8 IDs and
  exact offset-aware instants including positive fractions below one
  microsecond and textual `UTC`.
- [X] T005 Green T003–T004: Extend `parse_schedule_row`, `_decode` and
  `ScheduledMessageLookup.get` in
  `custom_components/hospitable/api/scheduled_messages.py` and read methods in
  `custom_components/hospitable/api/client.py` and
  `custom_components/hospitable/api/write_client.py`. Keep default decoding
  and projection semantics; make mode explicit, retain exact replacement time
  evidence without changing legacy timestamp handling, use the schedule
  executor for bulk decoding, and keep body data out of reprs.

### A2: Private dispatch, cooldown and confirmation

- [X] T006 [P] Red: Add `tests/api/test_scheduled_message_placeholder_patch.py`
  for one PATCH with a once-encoded single opaque ID segment and only
  `{"message": final_text}`. Require HTTP 200 typed data with exact ID/body,
  valid zone and pending metadata. Accept alternate offsets/spellings for
  the same instant; reject unequal submicrosecond instants, due/terminal
  confirmation, wrong or missing fields, redirects, other 2xx, 5xx and
  transport loss. Advance UTC after auth and during awaited decode; prove
  strictly future at dispatch and after decode, zero retries or read-back,
  and distinguish preparation failure, 400/404 and indeterminate outcomes.
- [X] T007 [P] Red: Add
  `tests/api/test_scheduled_message_placeholder_transport.py` for both legs'
  401/403/429 and no replay; assert monotonic cooldown before preparation
  and again after awaited authentication on GET and PATCH. Cover Retry-After
  precedence (seconds/date), usable reset, invalid guidance and bounded
  fallback jitter, exact expiry, no deadline shortening after concurrent
  completion, GET not clearing the update streak, spec 006 sharing,
  independent entries and separate read cooldown shared by lookup modes.
  Inject response, request and nested exception sentinels; check request-local
  debug/trace records, reprs and cause chains; prove unrelated HTTP still logs.
- [X] T008 Green T006–T007: Implement the replacement-only exact original time
  variant of `confirmed_time` in
  `custom_components/hospitable/api/scheduled_message_updates.py` and the
  text-only entry point on `HospitableWriteClient` in
  `custom_components/hospitable/api/write_client.py`. Compose pinned admission
  with a fresh UTC cutoff after preparation, compare exact time at confirmation,
  and preserve existing edit/reschedule contracts. Reuse
  `ScheduleUpdateTransport` and `ScheduleCooldown` in
  `custom_components/hospitable/api/schedule_transport.py` and
  `custom_components/hospitable/api/scheduled_messages.py`; add lookup dispatch
  cooldown and request-local log shielding in
  `custom_components/hospitable/api/client.py`. Strip raw payloads and causes;
  no speculative conditional headers, retry, or probing.
- [X] T009 Run the new A tests and spec 005/006 regressions with `uv run pytest`
  on `tests/api/test_scheduled_messages.py`,
  `tests/api/test_scheduled_message_updates.py`,
  `tests/api/test_scheduled_message_update_outcomes.py` and
  `tests/api/test_schedule_cooldown.py`. Audit actual v2 request counts and
  absence of response/body/transport leaks before starting HA work.

**A exit**: Full exact-head CI for A1 and A2 red and green; spec 005/006 client
regressions pass; no retries, transport/payload leaks or default metadata
changes. **Deferred**: registry lifecycle and account/reauth to B/C;
full script-to-provider checks to D.

## Phase 3 / B: User Story 3 — Inspect the resolved body on demand (P3)

**Goal**: Preserve the response-only GET action and add strict per-call body
opt-in (spec 007 FR-001, FR-002, FR-005, FR-012, FR-013).

**Independent test**: Through `hass.services.async_call`, compare omitted,
`false`, and `true` on the same mixed schedule. Omitted/false exactly match
legacy sorted metadata; true adds only exact text or null for eligible rows.
An eligible malformed body fails only true, without a partial result.

- [X] T010 [P] [US3] Red: Extend `tests/actions/test_get_scheduled_messages.py`
  for exact keys, stable chronological order on unsorted/equal-time rows,
  unchanged cutoff and terminal filtering, text with whitespace, missing/null
  body, malformed eligible versus ineligible body, empty 200 versus scoped
  404 versus error, and one GET/no write. Preserve UUID versus registered
  reservation-status sensor targeting across checkout: use a valid current
  `reservation_id`; reject missing, unavailable or cross-entry evidence.
- [X] T011 [P] [US3] Red: Add
  `tests/actions/test_scheduled_message_lookup_privacy.py` for genuine boolean
  only and unsupported keys (including non-string) and wrong target/account
  types rejected without `probatio.Invalid` or registry raw-data debug output.
  Exercise explicit/sole/multiple/unloaded entries, 401 reauth scoped to the
  chosen account, 403 never reauth, 429 guidance/zero calls while blocked, and
  sanitized errors with no underlying text. In
  `tests/actions/test_localisation.py`, add red checks for the
  `include_message` field, boolean selector and help; keep legacy checks active.
- [X] T012 [US3] Green T010–T011: Use a whole-input `probatio.Schema` callable
  in `custom_components/hospitable/actions/schemas.py`; keep
  `SupportsResponse.ONLY` in `custom_components/hospitable/actions/__init__.py`.
  In `custom_components/hospitable/actions/get_scheduled_messages.py`, retain
  legacy cutoff, sorting, targeting and chosen-entry errors; handle malformed
  opted-in eligible bodies after filtering and project only the allowlist via
  `custom_components/hospitable/actions/response.py`.
- [X] T013 [US3] Complete lookup help for T011 in
  `custom_components/hospitable/services.yaml`,
  `custom_components/hospitable/strings.json` and
  `custom_components/hospitable/translations/en.json`: boolean selector, text
  opt-in only, and trace-retention warning. In the same B green commit
  add `include_message` to the `get_scheduled_messages` entry in
  `US2_EXPECTED_FIELDS` in `tests/actions/test_localisation.py`; rerun
  `tests/actions/test_get_scheduled_messages.py` and
  `tests/actions/test_registration.py` for compatibility and no lifecycle I/O.

**B exit**: Full exact-head CI on B red and green; unchanged lookup targeting,
request/response defaults and loaded-account lifecycle verified locally.
**Deferred**: metadata-only lookup → edit composition to D.

## Phase 4 / C1: User Story 1 — Fill markers in a chosen message (P1, MVP)

**Goal**: A current explicit ID updates only that pending message and preserves
the exact original send instant (spec 007 FR-003–FR-006, FR-008–FR-013).

**Independent test**: With two matching pending messages, pass a metadata-only
lookup ID directly and a textual `0007` value. The selected row alone changes,
and no data is returned. A bad explicit ID never selects the alternative;
an unreadable body on the other eligible row does not block the valid ID.

### C1a: Pure selection and transformation

- [X] T014 [P] [US1] Red: Add
  `tests/actions/test_placeholder_explicit_selection.py` with frozen UTC for
  unique supplied ID, duplicate chosen ID even in ineligible history,
  missing/stale ID with a valid alternative, sent/cancelled/failed/due target,
  unreadable or marker-missing chosen body, and valid chosen body beside an
  unreadable eligible neighbor. A row less than one microsecond ahead of a
  whole-microsecond cutoff must still qualify.
- [X] T015 [P] [US1] Red: Add `tests/actions/test_placeholder_literal_edit.py`
  for original occurrences, exact case, pattern-like literals, adjacent spans,
  untouched Unicode/whitespace, literal inserted marker text, both pair orders
  in cross-overlap, self-overlap (`aa` in `aaa`), deletion and blank output.
- [X] T016 [US1] Green T014–T015: Add pure selection and transformation in
  `custom_components/hospitable/actions/scheduled_message_placeholders.py`.
  Count the chosen ID across all rows; enumerate original literal spans with
  single-character advancement, sort and reject intersections, then join
  untouched slices with exact values once. Keep text out of errors and reprs.

### C1b: Explicit action, admission and outcome mapping

- [X] T017 [P] [US1] Red: Add
  `tests/actions/test_placeholder_replacement_schema.py` for registered
  single/multiple native list/tuple pairs, exact textual zeroes and whitespace,
  opaque ID preservation, and rejection of null/blank/nontext ID, bad UUID,
  missing/unknown fields, invalid pair shapes/types, empty list, duplicate/blank
  markers, invalid UTF-8 and arbitrary private keys before any request. Assert
  safe "no update submitted" guidance, zero HTTP requests, clean error
  chains/logs and `SupportsResponse.NONE`.
- [X] T018 [P] [US1] Red: Add
  `tests/actions/test_placeholder_explicit_replacement.py` with respx for
  success beside a matching or unreadable neighbor; zero PATCH for partial
  scope, invalid metadata, wrong reservation/account, absent marker,
  duplicate/terminal/due target, overlap or blank result. One PATCH if the
  instant is still future by less than a microsecond; zero when transformation
  or awaited token preparation crosses that instant. Cover unload/reload or
  cooldown between legs, 401 reauth for only the pinned current entry without
  replay, 403 never reauth and 429 wait on either leg. For input, account
  binding, schedule read, selection/edit preparation and pre-dispatch
  admission failures, assert caller-visible, sanitized "no update submitted"
  guidance and zero PATCH requests. Input and binding failures make no HTTP
  requests. Definite rejection does not infer delivery; indeterminate after
  dispatch advises checking before another edit without claiming no change.
  Add separate, feature-specific strict-XFAIL nodes for missing registration,
  localization/help, the README heading and no-response privacy behavior.
  On red, do not edit or mark the built-in exact inventories listed in T019.
- [X] T019 [US1] Green T017–T018: Add whole-input validation in
  `custom_components/hospitable/actions/schemas.py` and explicit flow in
  `custom_components/hospitable/actions/replace_scheduled_message_placeholders.py`
  using the pinned `bind_schedule_update` in
  `custom_components/hospitable/actions/helpers.py`. Take one fresh body-aware
  scoped GET, select with fresh UTC, offload bulk work to the HA executor and
  admit one PATCH using the same binding and original instant. Map sanitized
  leg-specific errors outside handlers via
  `custom_components/hospitable/actions/scheduled_message_update_errors.py`.
  Register `SupportsResponse.NONE` in
  `custom_components/hospitable/actions/__init__.py`. In the same commit add
  fields and explicit-ID help in `custom_components/hospitable/services.yaml`,
  `custom_components/hospitable/strings.json` and
  `custom_components/hospitable/translations/en.json`; add the dedicated action
  heading and explicit-ID usage to `README.md`. Align the built-in exact
  inventories on this green head: add the service to the no-response set in
  `tests/actions/test_registration.py`, add its exact fields to
  `US2_EXPECTED_FIELDS` in `tests/actions/test_localisation.py`, satisfy the
  registration-driven heading check in `tests/test_documentation.py`, and add
  it to `NO_RESPONSE_SERVICES` in `tests/actions/test_response_privacy.py`.
  Keep the privacy chokepoint check on the `None` return path and rerun
  `tests/test_response_pii_allowlist.py`, which imports that set; do not add
  the action to response-call fixtures. Keep all equality checks and legacy
  controls active. Keep omission fail-closed until C2; do not ship this
  slice alone.

**C1 exit**: Full exact-head CI on both red/green pairs; mocked explicit
registry matrix proves zero writes on failed preconditions, one text-only
write on success, no response, and no change to spec 006 actions.
**Deferred**: standalone marker targeting to C2; cross-action script,
full trace boundary and adjacent-message verification to D.

## Phase 5 / C2: User Story 2 — Find the intended message by markers (P2)

**Goal**: Allow ID omission only where the complete scoped schedule proves a
unique all-marker match (spec 007 FR-003–FR-013).

**Independent test**: Call only replacement with no ID against zero, one, and
two eligible all-marker matches plus subset and terminal rows. Exactly the
unique provable match writes. An unreadable eligible row blocks uniqueness.

### C2a: Pure marker selection

- [X] T020 [US2] Red: Add `tests/actions/test_placeholder_marker_selection.py`
  for zero/one/multiple/unprovable matches. Ignore unreadable bodies only on
  ineligible rows; reject chosen IDs repeated even by terminal rows. Order,
  send time and partial matches cannot select a winner.
- [X] T021 [US2] Green T020: Extend
  `custom_components/hospitable/actions/scheduled_message_placeholders.py`
  to require readable bodies for all eligible rows, exactly one full original
  body match and a unique chosen ID over all rows. Return distinct safe
  no-match, ambiguity and unreadable guidance without coupling the pure
  selector to transport or the HA registry.

### C2b: Omission mode and complete replacement help

Land the passing-controls portion of T023 after C2a green and before the
C2b red commit containing T022 and the failing help tests from T023.

- [X] T022 [P] [US2] Red: Cover registry-to-HTTP omission in
  `tests/actions/test_placeholder_marker_replacement.py`, with zero, one
  or multiple matches, partial schedule, duplicate ID, unreadable eligible
  versus terminal bodies and overlap. Pin
  one account when two have identical markers; account omission with multiple
  or an unusable selection makes no request; with a sole account it works.
  Assert safe "no update submitted" guidance and zero PATCH for failed
  binding, read, selection/edit preparation or admission; check
  markers/reservation or specify a fresh lookup ID as appropriate. Prove
  the omission-specific behavior rather than just the existing fail-closed
  response. Verify one text-only PATCH on admitted success.
- [X] T023 [P] [US2] First add already-passing lifecycle controls in
  `tests/actions/test_scheduled_message_update_lifecycle.py` for no unsolicited
  schedule requests at setup/reload/idle, first/last-account registration and
  unload in flight using the explicit-ID action already delivered by C1b.
  Commit and push these tests alone without XFAIL or production changes; wait
  for full exact-head CI before C2b red. Keep all lifecycle controls active
  on red and green. Separately add genuinely failing optional-ID and dual-mode
  help tests in `tests/actions/test_localisation.py`; prove their intended
  failures and include only these strict-XFAIL nodes with T022 on C2b red.
- [X] T024 [US2] Green T022 and T023 help tests: Route only omitted IDs to marker
  selection in
  `custom_components/hospitable/actions/replace_scheduled_message_placeholders.py`
  and share the unchanged admission, literal edit and outcome path. Preserve
  the existing registration/lifecycle behavior. Keep account selection and
  cooldown on the pinned runtime.
- [X] T025 [US2] Complete replacement help for T023 in the C2b green commit:
  `custom_components/hospitable/services.yaml`,
  `custom_components/hospitable/strings.json`,
  `custom_components/hospitable/translations/en.json` and `README.md`. Show
  UUID/account scoping, metadata-only lookup ID, both YAML pair forms with
  quoted numeric-looking text and native templating. Explain no-match,
  ambiguity, unconfirmed recovery, no immediate send, opt-in text and private
  traces. State that one fresh GET and one text-only PATCH are not atomic,
  concurrent edits can be overwritten even if confirmed, and continued
  rule/reservation synchronization after API edits is unknown (do not claim
  detachment).

**C exit**: Full exact-head CI on each C1/C2 red and green and the separate
T023 passing-controls head; registry matrix proves both modes' preconditions,
body privacy, account isolation and no response data. **Deferred**: full
cross-action script, trace boundary and adjacent-message effects to D.

## Final Phase / D: Integrated validation and polish

- [X] T026 [P] Add the deferred mock script contract in
  `tests/actions/test_scheduled_message_placeholders_e2e.py`: replay both YAML
  examples and compose `response_variable` metadata-only lookup → native
  templated `data` replacement. Exercise flat/nested pairs and tuple/list
  template results with numeric-looking ID and exact `"0007"` leaves. Verify
  one lookup GET plus one fresh replacement GET and one PATCH under the same
  reservation/account, exact original future instant, untouched neighboring
  rows/template fields and zero sends/reschedule/cancel/restore/create calls.
- [X] T027 [P] Add deferred boundary coverage in
  `tests/actions/test_scheduled_message_placeholders_privacy.py`: inspect
  integration/request-local logs, `__cause__`/`__context__`, results, HA state
  and diagnostics with synthetic sentinels in raw fields, headers/provider
  content and nested failures. Assert no persisted text or integration-added
  trace payload; only the opted-in `message` field exposes eligible text.
  Treat HA traces/events as a framework boundary, not a redaction promise.
  Verify no write retry or read-back for indeterminate outcomes.
- [X] T028 Add a feature note under `releasenotes/notes/` with
  `uv run reno new scheduled-message-placeholders` and `uv run reno lint`;
  no release or version bump. Check final help describes actual limits and
  unchanged legacy edit/reschedule behavior.
- [X] T029 Run the full automated matrix in
  `specs/007-scheduled-message-placeholders/quickstart.md`, A–C regressions
  and D coverage, full local hooks/tests and exact-head CI. If a fix is
  needed, use its own strict-XFAIL red and separate green checkpoint, not an
  unmarked failing test or deferred unit test. Check that no feature XFAILs
  or temporary ignores remain.
- [X] T030 After green CI, follow the fixture, reset, timer and scoring rubric
  in [the synthetic author check](quickstart.md#synthetic-author-check).
  Record counts and outcome for spec 007 SC-003; with fewer than five,
  report unverified, not passed. No real account or guest data.
- [X] T031 Record completed tasks and evidence in
  `specs/007-scheduled-message-placeholders/tasks.md` in a separate signed
  task-tracking commit, never bundled with code, tests or help. Recheck full
  CI on the final PR head, including after bookkeeping or review fixes.

**D exit**: Exact-head full CI, all quickstart and deferred automated scenarios
run, no stale markers/ignores, no privacy/compatibility regressions (spec 007
SC-001, SC-002, SC-004). Report measured or unverified human usability
separately (spec 007 SC-003). No deferred automated tests remain.

### Execution evidence

Checkpoint results and exact-head CI evidence are recorded in
[PR #238](https://github.com/tykeal/homeassistant-hospitable/pull/238).
Each red used scoped `--runxfail`, then ran the ordinary full suite with
strict XFAILs and no XPASS. Subsequent green commits removed the satisfied
markers and temporary import ignores.

| Checkpoint | Red SHA and expected failures | Green SHA and passing tests |
| --- | --- | --- |
| A1 | `26081b0` (50), `8584228` (54 after review) | `db214fe` (980) |
| A2 | `1062790` (44) | `9369f71` (1,024) |
| B | `49fec2d`, typing follow-up `7b364d2` (26) | `9357728` (1,050) |
| C1a | `bfed473`, poll-clock test fix `f77fccc` (23) | `219df7d` (1,073) |
| C1b | `5d5dd72` (66) | `cbc625a` (1,139) |
| C2a | `2b744d3` (13) | `eba46a1` (1,152) |
| T023 passing controls | Not applicable | `11e2b12` (1,154) |
| C2b | `ffa4955` (14) | `e23b672` (1,168) |
| D integration and note | Not applicable | `c18b096` (1,176) |

- Setup baseline: 926 passing tests and 97% production coverage. T009 ran
  218 mocked client and regression tests before registry changes.
- D quickstart: 218 focused API tests, 277 focused action tests and 1,176
  full-suite tests on each local Python version (3.14 and 3.15). Production
  coverage was 97% (117 of 3,576 statements missed); Ruff, current and
  CI-pinned mypy, all-files hooks and `reno lint` passed. No feature XFAILs
  or temporary type ignores remain.
- The `c18b096` implementation head passed 19 CI checks, with two conditional
  skips and all 14 required contexts successful. Native independent
  rubber-duck review of the complete implementation diff reported no
  material findings. The review environment could not run pytest; the
  local and CI runs above provide that verification.
- **SC-003: unverified.** Zero of five human automation authors participated;
  no timing, first-edit scores or recovery answers were collected. Automated
  mock tests are not substitutes. No live provider, account, or guest was used.

## Dependencies and parallel execution

```text
Setup → A1 → A2 → B (US3) → C1a → C1b (US1)
                                    ↓
                                 C2a → T023 controls → C2b (US2) → D
```

US1 consumes the already present metadata-only lookup contract, not US3's
body projection; B precedes C by the plan's integration order. US2 builds on
US1's admission and update flow but can be exercised without calling lookup.
US3 can be tested without replacement. `[P]` denotes work on separate files
within a slice, not permission to cross a phase or push multiple checkpoints
at once.

| Slice / story | Parallel example | Join |
| --- | --- | --- |
| A1 / shared | T003 HTTP envelope tests and T004 typed rows tests | T005 |
| A2 / shared | T006 PATCH outcome tests and T007 cooldown/privacy tests | T008 |
| B / US3 | T010 compatibility matrix and T011 registry privacy/help | T012–T013 |
| C1 / US1 | T014 target tests and T015 literal edit tests; after C1a, T017 schema and T018 HTTP tests | T016, then T019 |
| C2 / US2 | After the separate T023 lifecycle gate, T022 marker HTTP tests and T023 red help tests | T024–T025 |
| D / shared | T026 script fixtures and T027 privacy boundary tests | T029 |

## Implementation strategy

Validate A before touching HA actions; deliver B as an independently
verifiable compatibility increment. The MVP user workflow is US1: obtain a
metadata-only ID and replace literal markers in just that message. Validate it
at C1 without claiming a shippable subset. Complete C2 for the required
omission mode, then D before considering the feature ready. Do not add provider
probes, conditional headers, retry, extra read, persistence, or background
work to compensate for the acknowledged race.
