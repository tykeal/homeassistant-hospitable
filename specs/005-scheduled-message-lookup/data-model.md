<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Data Model: Scheduled Message Lookup

## Lookup Context

A call binds exactly one loaded Hospitable config entry to one reservation
UUID. Reuse the existing selection and target resolution, then validate
UUID syntax and the entity's registered sensor kind. The entity must
be a reservation-status sensor for that entry and currently expose its
`reservation_id`. The client
uses only that entry's credentials. Capture one UTC cutoff after validation
and before issuing the request. Neither the context nor its results are
persisted. The scheduled-message client keeps only transient per-entry
throttle state (deadline and fallback escalation), not schedule data.
See the [contract](contracts/scheduled-messages.md#upstream-boundary)
for admission rules (spec 005 FR-001, spec 005 FR-002, spec 005 FR-007).

## Provider Schedule and Row

The 200 envelope must be an object with an explicit array `data`. See
[research.md](research.md) for the wire fields and semantics. Validate
each row as an object before filtering. The lookup needs a nonempty
string `id`, offset-aware `scheduled_for`, IANA `timezone`, and actual
boolean `failed`. Validate any non-null `sent_at` or `cancelled_at` as
offset-aware `date-time`; absent and null have the same meaning. Do not
guess missing values for required fields or coerce invalid types.

Project parsed inputs into typed per-call metadata. Discard provider
context, including fields the action does not use and unknown fields.
Raw payloads, validation excerpts, and exception chains containing raw
values must not escape into any observable output. A malformed envelope
or row, or observable evidence of missing rows, invalidates the whole
lookup, even when some rows would have been ineligible (spec 005 FR-003,
spec 005 FR-005, spec 005 FR-006).

## Eligibility and Result

Each row is a snapshot, not an entity with local transitions. A sent,
cancelled, or failed row is ineligible; a remaining row is eligible only
if its scheduled instant is strictly after the cutoff. Sort eligible
rows by instant; keep all messages with equal timestamps without
promising their relative order. Each response row contains only the
opaque upstream `id` and `scheduled_send_time` (an offset-aware string
representing the scheduled instant). Use the action-specific allowlist
at the shared response boundary (spec 005 FR-003, spec 005 FR-004,
spec 005 FR-006).

A completed lookup is either found (including an empty eligible array)
or not found in the selected account. Failed lookups produce no response
object. Repeated admitted calls re-read the schedule; they preserve
upstream IDs, do not store prior rows, and can observe state changes
reported by Hospitable (spec 005 FR-004, spec 005 FR-005, spec 005 FR-007).
