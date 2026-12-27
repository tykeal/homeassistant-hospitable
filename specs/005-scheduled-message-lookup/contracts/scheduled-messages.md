<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Interface Contract: Scheduled Message Lookup

## Home Assistant Action

`hospitable.get_scheduled_messages` is response-only. Automations must
set `response_variable`. The action help explains this, both targets,
account selection, and the result fields (spec 005 FR-001).

| Input | Contract |
| --- | --- |
| `reservation_uuid` | UUID string; confirmation codes are invalid |
| `entity_id` | Selected account's Hospitable reservation-status sensor with a current UUID in `reservation_id` |
| `config_entry_id` | Optional loaded Hospitable config entry; required if more than one is loaded |

Supply exactly one target. Bad selection, missing or conflicting targets,
and wrong-account sensors produce validation errors before transport. A
direct UUID never triggers an account search or fallback (spec 005 FR-001,
spec 005 FR-002). The action follows the existing registration lifecycle:
after last-entry unload, the service is absent and Home Assistant rejects
the call before dispatch, not with an action validation error.

| Response key | Type and meaning |
| --- | --- |
| `reservation_uuid` | Target UUID string, provided directly or resolved from the sensor |
| `found` | Boolean; false only for the endpoint's 404 in the selected account |
| `messages` | Array of objects with only `id` (upstream string) and `scheduled_send_time` (ISO 8601 with offset, including `Z` for UTC) |

A valid 200 yields `found: true`, even when nothing qualifies. A 404
yields `found: false` and `messages: []`. A non-success other than that
404, malformed data, an incomplete result, or a transport failure raises
an actionable Home Assistant error with no response. In particular,
401 initiates reauthentication only for the selected entry without
retrying, 403 describes access/capability without reauth, and 429
(including local cooldown rejection) gives safe retry guidance. Action
errors use fixed safe wording and validated timing only, never a
provider excerpt, payload, validation detail, or raw exception chain
in errors, logs, diagnostics, or state
(spec 005 FR-003, spec 005 FR-004, spec 005 FR-005, spec 005 FR-006).

## Upstream Boundary

On an admitted invocation (validated, outside cooldown), the API client
issues one authenticated GET
to `/v2/reservations/{identifier}/scheduled-messages` with the selected
account's existing PAT and resolved UUID. No speculative pagination,
reservation existence probe, or scheduled-message mutation is part of
the action. A 206, a truncation indication, or paging metadata showing
more rows (such as a next link or a total greater than the returned row
count) cannot be accepted as a complete result. No provider link is
followed. Do not import message-send quotas
(spec 005 FR-002, spec 005 FR-003, spec 005 FR-005, spec 005 FR-007).

Typed API errors carry the endpoint template (no resolved UUID), HTTP
status when available, and a redacted body excerpt when there is a body.
Use fixed `[redacted]` if an excerpt cannot be safely retained. Raw
bodies, provider details, headers, and transport or parser exceptions
must not escape via error attributes, logs, or exception chains.

The scheduled-message client treats 429 as authoritative. Keep only
transient cooldown state per loaded entry. Honor a validated
`Retry-After` or other documented retry/reset metadata if present, never
resuming before any valid upstream deadline. Do not assume headers are
present or invent a reset header. If none provides usable guidance, use
bounded exponential backoff with jitter for consecutive throttles.
Bound only the fallback; a valid upstream wait is not capped. During
cooldown fail immediately with safe retry guidance without HTTP or
extending the cooldown. After it expires, admit a new explicit call;
reset escalation after a successful lookup. No sleep-and-replay, extra
polling, or persisted cooldown or schedule state. Other entries and
client operations are unaffected (spec 005 FR-005, spec 005 FR-007).

See [the data model](../data-model.md) for validation and eligibility,
and [research](../research.md) for the REST schema and evidence.
