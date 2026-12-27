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
spec 005 FR-002).

| Response key | Type and meaning |
| --- | --- |
| `reservation_uuid` | Target UUID string, provided directly or resolved from the sensor |
| `found` | Boolean; false only for the endpoint's 404 in the selected account |
| `messages` | Array of objects with only `id` (upstream string) and `scheduled_send_time` (ISO 8601 with offset, including `Z` for UTC) |

A valid 200 yields `found: true`, even when nothing qualifies. A 404
yields `found: false` and `messages: []`. A non-success other than that
404, malformed data, an incomplete result, or a transport failure raises
an actionable Home Assistant error with no response. In particular,
401 follows existing credential-recovery conventions, 403 describes
access/capability without scope-related reauth, and 429 gives safe retry
guidance using valid retry metadata where available. Do not surface a
provider response excerpt in errors, logs, diagnostics, or state
(spec 005 FR-003, spec 005 FR-004, spec 005 FR-005, spec 005 FR-006).

## Upstream Boundary

On a valid invocation only, the API client issues one authenticated GET
to `/v2/reservations/{identifier}/scheduled-messages` with the selected
account's existing PAT and resolved UUID. No speculative pagination,
reservation existence probe, or scheduled-message mutation is part of
the action. A 206, a truncation indication, or paging metadata showing
more rows (such as a next link or a total greater than the returned row
count) cannot be accepted as a complete result. No provider link is
followed. Do not import rate limits documented for a different endpoint
(spec 005 FR-002, spec 005 FR-003, spec 005 FR-005, spec 005 FR-007).

See [the data model](../data-model.md) for validation and eligibility,
and [research](../research.md) for the REST schema and evidence.
