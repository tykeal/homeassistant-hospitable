<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Implementation Plan: Scheduled Message Lookup

**Branch**: `005-scheduled-message-lookup-plan` | **Date**: 2026-12-27

**Input**: [Spec 005](spec.md), merged at `47bae73` via #220;
[issue #217][issue].

**Status**: Design and task planning complete. No implementation.

## Summary

Design an on-demand, response-only `hospitable.get_scheduled_messages`
action for one loaded account and one reservation UUID. Return only the
complete set of pending future message IDs and offset-aware times or
a safe, actionable error. Use the endpoint-specific OpenAPI operation as
the upstream contract; see [research.md][research].

## Technical Context

- **Language/Version**: Python 3.14.
- **Primary dependencies**: Home Assistant async services, core-provided
  `httpx2` and `probatio`, existing Hospitable v2 client and PAT.
- **Storage**: No persisted state or schedule storage; keep per-call
  data and only the scheduled-message client's transient per-entry
  cooldown state. Existing credential storage is unchanged.
- **Testing**: `uv`, `pytest-homeassistant`, `respx` (`-p no:respx`);
  synthetic fixtures and fixed clock, no live network.
- **Target platform / project type**: Home Assistant custom integration;
  no new compatibility floor or dependencies.
- **Performance and scope**: One scheduled-message GET for one selected
  account and UUID per admitted invocation; no HTTP on cooldown.
  No replay, follow-up probe, paging, polling, startup prefetch,
  entity creation, schedule history, or mutation.
- **Constraints**: One UTC cutoff captured at lookup start, before I/O.
  Metadata only, regardless of the guest-contact setting. No live
  account validation or new credential requirement.

## Constitution Check

- **I, IX, XII — TDD and phases**: Prove the API
  client before the Home Assistant action. For each slice, use a tests-only
  strict `xfail(raises=..., reason=..., strict=True)` commit with a
  `spec 005 FR-NNN` citation in each reason. Run `--runxfail` scoped to the
  new nodes to verify the intended failure, then run the normal suite.
  In a separate green commit, remove satisfied markers and deferred-import
  ignores; rerun scoped tests and the full suite. Push client red alone
  and open the implementation PR there. Push each succeeding checkpoint
  separately to that same PR; verify and record checks at its exact
  head SHA before advancing. Do not batch heads or do manual validation
  before final integration CI. Commit task checkboxes separately and
  require green checks at that final PR head.
- **II, X — API and privacy**: Reuse the v2 client, credential path, and
  typed error handling. Validate the contract before exposing any result.
  Do not issue speculative page requests. Translate known errors with
  fixed safe messages. Typed client errors retain a safe endpoint
  template, status when available, and a redacted body excerpt
  (`[redacted]` if necessary); do not expose the excerpt in HA or
  propagate raw provider detail or exception chains at either boundary.
  On 401 start reauth only for the selected entry without replay; never
  start reauth on 403. The scheduled-message client honors validated
  documented retry/reset metadata on 429, or applies bounded exponential
  backoff with jitter if none is usable. The cap applies only to
  fallback; fail without HTTP during the per-loaded-entry cooldown.
  Do not change other clients or reuse message-send quotas.
- **VII, VIII, XI — UX and budget**: Reuse loaded-account/UUID resolution,
  including sensor ownership; require a response variable. Use existing
  service removal on last-entry unload; reject unusable selection before
  HTTP while registered. No new webhook handling, coordinator, or
  background work.
- **III–VI — Change hygiene**: Docs only at this stage; use SPDX and,
  once publishable, an atomic signed DCO commit with Copilot attribution,
  local hooks, and the required PR CI and review gates.

**Gate result**: Phase 0 passes on the endpoint-specific OpenAPI
contract and documented interpretations, not on live observations.
Post-design check passes: the API client owns authenticated transport
and validation, the action owns account/target selection and safe
translation, and the shared response boundary owns the output allowlist.
The general pagination requirement applies where paging is part of the
endpoint contract. Here, partial-response evidence fails closed rather
than triggering speculative requests. No exception is needed.

## Project Structure

### Documentation (this feature)

```text
specs/005-scheduled-message-lookup/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── scheduled-messages.md
└── tasks.md
```

See [tasks.md](tasks.md) for execution order. No code is part of this stage.

### Source Code (repository root)

Reuse `custom_components/hospitable/api/` for transport and typed
validation, `actions/helpers.py` for account/UUID selection, and
`actions/__init__.py` for response-only registration. The existing target
helper alone is not strict enough for spec 005 FR-001. Add action-scoped
validation for UUID syntax on both the direct and sensor-resolved path.
Verify the entity registry identifies a Hospitable reservation-status
sensor for the selected account; do not infer its type from its name or
the presence of `reservation_id`. Keep existing callers unchanged.
Follow the typed
translation pattern in `actions/get_messages.py`, but do not reuse its
sent-message projection or assume its 404 or rate-limit rules apply.
Project only the approved keys inside `actions/response.py` through a
scheduled-message-specific allowlist; the general recursive serializer
does not remove arbitrary unknown keys or message text. Put action help
in `custom_components/hospitable/services.yaml` and localized strings.
The [interface contract][contract] and [data model][model] specify the
boundary; keep transport handling out of entities and coordinators.

## Implementation Checkpoints and Validation Scope

1. **Client red/green**: Mock the documented
   envelope, discriminator types, timestamp offsets, empty/missing/access
   distinction, and completeness rules (spec 005 FR-003, spec 005 FR-004,
   spec 005 FR-005, spec 005 FR-006).
   Exercise malformed JSON, unknown or missing required-for-classification
   values, invalid timestamps, incomplete results, 400/401/403/429, and
   timeout. Assert no success with partial data and no sensitive error
   details; assert that truncation evidence fails without another request.
   With deterministic time and jitter, verify valid, absent, and malformed
   retry/reset guidance, uncapped valid upstream waits, bounded fallback,
   zero HTTP during cooldown, new admission after expiry, and entry isolation.
   Exit with a fully validated typed result and green CI; defer action
   service-bus checks until the client is proven.
2. **Action red/green**: Drive the real HA service bus. Verify single and
   multi-account selection, sensor parity and account ownership, rejection
   before HTTP for non-UUID values, other same-account sensors (including
   a task sensor with `reservation_id`), or no response request, no account
   fallback, and actionable errors with no response data, including 401
   reauth only on the selected entry with no replay (spec 005 FR-001,
   spec 005 FR-002, spec 005 FR-005). With a single fixed cutoff, check
   past/equal-time, sent, cancelled, failed and future rows, equal future
   times, sort by instant across offsets, unchanged IDs, and a changed
   schedule on the next call (spec 005 FR-003, spec 005 FR-004).
   Exit with the full action and localized help passing CI.
3. **Privacy and lifecycle**: Put synthetic sensitive sentinels in
   success, HTTP 400, and malformed-response payloads. With both contact
   settings, check exact response keys and absence of sentinels in logs,
   exceptions (including tracebacks), diagnostics and entity state.
   Record methods/calls to verify no
   scheduled GET before invocation, including restart/refresh, and one
   scheduled-message GET per admitted invocation. Verify last-entry
   unload removes the service and subsequent dispatch makes no scheduled
   HTTP; check zero-loaded resolver rejection separately (spec 005 FR-002,
   spec 005 FR-006,
   spec 005 FR-007). These checks gate the corresponding client or action
   slice, not a later cleanup phase.

Use focused `uv run pytest --runxfail <new-node-ids>` for each red slice;
run `uv run pytest tests/`, `uv run ruff check custom_components/ tests/`,
and `uv run mypy` for each checkpoint. See [quickstart.md][quickstart]
for mocked final validation, including selected-entry-only 401 reauth.

[issue]: https://github.com/tykeal/homeassistant-hospitable/issues/217
[research]: research.md
[contract]: contracts/scheduled-messages.md
[model]: data-model.md
[quickstart]: quickstart.md
