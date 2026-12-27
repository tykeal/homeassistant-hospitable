<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Implementation Plan: Scheduled Message Updates

- **Feature**: `006-scheduled-message-updates`
- **Plan branch**: `006-scheduled-message-updates-plan`
- **Date**: 2026-12-27
- **Spec**: [spec.md](spec.md)

## Summary

Add two independent Home Assistant actions. Edit makes one text-only
PATCH by exact lookup ID. Reschedule first reads one reservation's current
schedule in the selected account, verifies the exact pending row and its
zone, and makes one time-only PATCH. Both require a confirmation specific
to the requested change and never replay or send immediately.

## Technical Context

- **Language/Version**: Python ≥3.14.2; type-check against 3.14.
- **Primary Dependencies**: Home Assistant's `httpx2` and `probatio`;
  standard-library `datetime`/`zoneinfo`; existing PAT abstraction.
- **Storage**: No schedule cache, history, or new persisted data.
  Cooldown only in loaded entry runtime; decoded rows are call-local.
- **Testing**: `uv`, `pytest-homeassistant`, `respx` with `-p no:respx`,
  frozen/injected clocks, synthetic schedules and tokens only.
- **Target Platform**: Existing Home Assistant 2026.11+ integration.
- **Project Type**: HACS custom integration with action and REST interfaces.
- **Performance Goals**: Zero idle requests; at most one PATCH for edit,
  and one targeted GET plus one PATCH for reschedule; no pages, delays,
  background requests, or extra verification reads.
- **Constraints**: Public Hospitable API v2 only; no new token scopes,
  dependencies, polling, UI timezone override, or change to spec 005's
  lookup response. Offload IANA data loading from the event loop.
- **Scale/Scope**: One loaded account and one message per call.

## Constitution Check

| Gate | Pre-research and post-design disposition |
| --- | --- |
| I, XII — TDD, typing, coverage | Pass: strict XFAIL test-only commits and separate green commits for each implementation slice; exact-head CI and no coverage regression. This PLAN has no production code or test additions. |
| II, X — API and privacy | Pass: isolated write capability, existing PAT interface, typed and sanitized outcomes, no transport retry, no message retention. The reservation schedule operation has no documented pagination; keep spec 005's complete-array validation, reject partial data, and do not invent page routes. |
| III–VI — Changes and provenance | Pass: one docs-only plan change with SPDX, signing, DCO and authorship trailers; hooks and CI required. Future release note belongs with the user-visible implementation. |
| VII–IX — UX, performance and checkpoints | Pass: existing action conventions and lifecycle, bounded on-demand traffic, two separately verifiable stories, and safe outcome guidance. |
| XI — Real-time events | Not applicable: no webhooks, startup writes, or background processing. |

## Phase 0: Research

See [research.md](research.md) for the public contract, zone provenance,
confirmation criteria and alternatives. No live provider verification.

## Phase 1: Design

- [Data model](data-model.md): typed boundary, local-time validation and
  call states.
- [Contracts](contracts/scheduled-message-updates.md): action inputs,
  request shape, confirmations and safe failure guidance.
- [Quickstart](quickstart.md): planned synthetic scenarios and
  implementation checkpoint validation.

### Project Structure

```text
specs/006-scheduled-message-updates/
├── plan.md
├── research.md
├── data-model.md
├── contracts/scheduled-message-updates.md
└── quickstart.md

custom_components/hospitable/
├── actions/                 # schemas, account selection, handlers, lifecycle
├── api/                     # GET-only schedule and isolated typed PATCH
├── services.yaml
├── strings.json
└── translations/en.json
tests/
├── actions/                 # real HA action registry with mocked provider
└── api/                     # exact wire contract, decoders and cooldown
```

Reuse the existing service registration table and loaded-account selector;
support `None` for the new handlers without changing response-only
actions. Bind writes to the selected entry using the existing credential
abstraction and the isolated write capability (not the GET-only
client or coordinators). Keep cooldown state on the loaded entry rather
than on a short-lived write client. Keep action input/UX, wall-clock
validation, and transport evidence at their respective boundaries.

Extend `ScheduledMessage` and `_parse_row` in
`custom_components/hospitable/api/scheduled_messages.py` to retain the
already validated `timezone` internally. Carry the verified zone from the
matching preflight row into reschedule confirmation. Do not add it to
the existing lookup response.

`httpx2` logs the request URL at INFO. Scope transport log sanitization
to these action requests (including the preflight); suppress or redact
unsafe transport records without silencing unrelated clients or
changing global log levels. Use fixed route templates for any safe
integration diagnostics. Test with HTTP logging enabled.

## Implementation Checkpoints

Follow the [task checkpoint protocol](tasks.md#checkpoint-protocol-implementation-pr-only).
For each red/green pair below, verify the intended failures with scoped
`--runxfail`, then push a tests-only commit with explicit
`xfail(raises=..., reason=..., strict=True)` markers. Wait for green
required CI before implementing. Push the green commit separately, with
those markers and temporary ignores removed and the increment passing.
For every exit gate, run the full local gates and record the exact
implementation PR head SHA and green required CI check URLs before
advancing. Unit-level TDD is never deferred.

| Checkpoint | Independently testable increment | Exit gates | Higher-level tests deferred until prerequisites exist |
| --- | --- | --- | --- |
| Client (T003–T012) | Mocked transport proves both single-field PATCH variants, scoped preflight, typed outcomes and cooldown; spec 005 lookup still passes. | Open the implementation PR at client red (T007); require exact-head green CI at T007 and T012 before building HA handlers. | New action registry tests wait for the respective edit or reschedule slice. |
| Edit (T013–T021) | Lookup and edit through the HA registry change only text; verify the unchanged send instant and neighboring row without reschedule. | Exact-head green required CI at edit red (T016) and green (T021). | Reschedule registry and two-action lifecycle checks wait for reschedule; the full cross-action matrix waits for final verification. |
| Reschedule (T022–T029) | Lookup and reschedule through the HA registry move one message across a DST offset change, leaving text and its neighbor unchanged without invoking edit. | Exact-head green required CI at reschedule red (T024) and green (T029), including two-action lifecycle coverage at green. | Full cross-action matrix and human usability wait for both actions and final user help. |
| Final verification (T030–T034) | Run the full synthetic matrix across both actions and verify lookup compatibility, privacy and user help. | Exact-head green required CI at T032 before human evaluation, and again at T034 with coverage and review complete. | Human usability (T033) runs only after T032 is green and participants are available. Otherwise record **spec 006 SC-003 unverified** with the reason; automation is not a substitute. |

## Complexity Tracking

No constitutional exception requested. The one preflight is necessary to
verify reservation membership, current state and time zone; it is not a
lock. No Phase 2 artifacts are created by this plan.
