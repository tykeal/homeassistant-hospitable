<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Implementation Plan: Scheduled Message Placeholders

**Feature**: `007-scheduled-message-placeholders` |
**Plan branch**: `docs/007-placeholders-plan` |
**Date**: 2026-12-27 | **Spec**: [spec.md](spec.md)

**Input**: Spec 007 as merged in #233 (`19c7472`), for #232.

## Summary

Keep schedule lookup metadata-only by default and optionally project the
exact resolved body. Add a separate no-response action that uses one
fresh reservation-scoped read to select an explicit ID or a unique
all-marker match and then attempts at most one text-only PATCH. Replace
literal spans in the original only, and require confirmation of the
exact ID, expected text and original still-future send instant.

**PM decision before implementation**: Accept the residual overwrite
risk or defer the feature. The published PATCH has no documented
conditional/versioned write; the GET and PATCH are not transactional.
Even valid confirmation cannot prove a concurrent edit was preserved.
Provider rule/reservation synchronization after API edits is not
established. Do not assume manual UI behavior also applies to PATCH.
See [research](research.md). This is a scope/risk handoff, not a
request to probe live or add a second read.

## Technical Context

- **Language/Version**: Python 3.14; fully typed, documented code.
- **Primary Dependencies**: Home Assistant's `httpx2` and `probatio`;
  Hospitable Public API v2 with existing PAT provider and path constants.
  No new dependency or minimum HA version change.
- **Storage**: None; bodies and pairs are call-local. Reuse transient
  cooldown state per loaded account; no history, cache or state writes.
- **Testing**: `uv`, `pytest-homeassistant`, `respx` with its pytest
  plugin disabled; mocked v2, controlled UTC and monotonic clocks,
  Home Assistant registry and script tests. No live provider requests.
- **Target Platform**: Existing Home Assistant custom integration,
  with HACS distribution unchanged.
- **Project Type**: Single Python integration.
- **Performance Goals**: Zero schedule I/O on lifecycle/idle; one GET
  maximum for lookup, one GET and at most one PATCH for replacement.
  No retry, extra page, read-back, scheduled task or rescheduling.
- **Constraints**: Preserve default lookup targeting, timing, sort
  and projection; keep edit/reschedule contracts unchanged. Pin one
  loaded account and strip raw content at exception/log boundaries.
- **Scale/Scope**: One complete reservation schedule, one selection
  and one literal edit per call. Bound memory to that call's snapshot
  and spans; do not block the event loop on bulk decoding or matching.

## Constitution Check

Pre-research gate: passed for docs-only scope and use of existing stack.
Post-design gate: passed against the artifacts below, with the PM risk
decision above gating implementation. No exceptions requested.

| Principles | Design gate |
| --- | --- |
| I, XII — TDD and quality | Strict test-only red commits, separate green commits, typed/docstring-complete code, no coverage regression and exact-head full CI. PLAN adds no behavior. |
| II, X — API and privacy | All HTTP in typed clients. Validate wire fields, use fixed scope, sanitize causes and logs, isolate entry cooldown and reauth. No credential changes. |
| III–VI — change integrity | Atomic SPDX-covered docs, signed DCO and accurate co-authorship, local hooks including mypy and aislop, conventional titles. Future task tracking commits stay separate. |
| VII–VIII — UX and performance | Existing lookup defaults and lifecycle; explicit opt-in and safe guidance; bounded on-demand async work with no persisted text. |
| IX — sequencing | Complete and validate the client before dependent actions; exit gates and permitted higher-level deferrals are listed below. |
| XI — webhooks | Not applicable; no events, polling changes, startup backfill or webhook path added. |

## Project Structure

### Documentation (this feature)

```text
specs/007-scheduled-message-placeholders/
├── plan.md
├── research.md
├── data-model.md
├── contracts/
│   └── scheduled-message-placeholders.md
└── quickstart.md
```

### Source Code (repository root)

```text
custom_components/hospitable/
├── api/
│   ├── client.py
│   ├── schedule_transport.py
│   ├── scheduled_messages.py
│   ├── scheduled_message_updates.py
│   └── write_client.py
├── actions/
│   ├── __init__.py
│   ├── get_scheduled_messages.py
│   ├── helpers.py
│   ├── replace_scheduled_message_placeholders.py  # proposed
│   ├── response.py
│   ├── scheduled_message_update_errors.py
│   └── schemas.py
├── services.yaml
├── strings.json
└── translations/
tests/
├── api/
└── actions/
```

**Structure Decision**: Extend the spec 005 GET-only lookup and the
spec 006 private schedule-write client, keeping HTTP out of the
HA actions. Keep matching/replacement a pure, separately tested
action helper. Use the existing registry, account binding and
explicit response projection rather than adding coordinators,
entities or persistence.

## Design and implementation checkpoints

### Phase 0 — Research (this PLAN)

Resolve provider authority, optional bodies, validation/logging,
literal matching, time and cooldown decisions in [research](research.md).
Exit: all planning choices made and limits assigned a disposition; PM
handoff records the remaining risk rather than treating it as solved.

### Phase 1 — Design (this PLAN)

Define call-local [data](data-model.md), [HA action
contract](contracts/scheduled-message-placeholders.md) and synthetic
[quickstart](quickstart.md). Exit: recheck constitution and spec 007
FR-001 through FR-013, trace both HTTP legs and schema ingress to
caller-visible outcomes, and obtain independent review. No tasks,
implementation or release work in PLAN.

### Future implementation phases (not executed by PLAN)

For each behavioral increment below, keep existing passing controls
active and add any new passing controls in a separate tests-only,
non-XFAIL checkpoint. Push the C2b lifecycle controls after C2a green
and require full CI on that exact head before C2b red. The tests-only
red commit contains only genuinely failing tests marked `strict=True`
XFAIL with `raises=` and a requirement-specific reason. Scope
`--runxfail` to the new red nodes and prove the intended failure. The
ordinary local suite and hooks must pass. Push red **alone** as the
implementation PR head and wait for full CI on that exact head. Then
push the separate green commit, removing the satisfied markers and
temporary test-only import ignores in the same commit. Wait again for
full CI on its exact head. Repeat for each increment; do not batch red
and green in one push. Verify runs belong to the current commit (for
PR merge-ref jobs, the run must correspond to that PR head). Require
all repository and constitution checks, not only a targeted run or a
green summary for an earlier SHA. If the head changes, revalidate
before proceeding. No manual validation before green CI.

| Phase | Independently testable increment | Exit gate | Higher-level tests deferred |
| --- | --- | --- | --- |
| A. Client first (spec 007 FR-002, FR-006, FR-009–FR-012) | Mock the real HTTP boundary for mode-aware body parsing and complete metadata; prove private request scoping, admission/cooldown and replacement confirmation, including exact time and status/error classification. | Exact-head full CI for red and green; spec 005/006 client regressions green; prove no retries, no payload/transport leaks and no changed default metadata behavior before dependent HA work starts. | Registry lifecycle, account/reauth and full script-to-provider tests require HA actions. |
| B. Lookup opt-in (spec 007 FR-001, FR-002, FR-005, FR-012, FR-013) | Wire the strict schema and allowlist projection in the GET-only registry action; test omitted/false/true, malformed body isolation, safe errors and legacy targeting. | Exact-head full CI for red and green; existing request and response compatibility and unchanged lifecycle verified locally. | Cross-action metadata-only lookup → edit needs the replacement action. |
| C. Replacement (spec 007 FR-003–FR-013) | Test pure selection and literal transformation before production helpers, then registry/schema, pinned account, fresh submission cutoff, outcome mapping and action help. | Exact-head full CI for each red/green slice and the preceding C2b passing lifecycle controls; mocked registry matrix proves no write on any precondition failure, one text-only write on admission and no response data. | Full cross-action script, trace boundary and adjacent-message scenarios run at D. |
| D. Integrated validation (spec 007 SC-001–SC-004) | Run deferred end-to-end script/registry scenarios and documentation checks; exercise synthetic author/help validation after green CI. | Exact-head full CI, no remaining red markers or stale ignores from this feature, full quickstart matrix and no privacy/compatibility regressions. | None. Any behavior fix uses its own strict-XFAIL red and green commits. |

## Complexity Tracking

No constitution deviations.
