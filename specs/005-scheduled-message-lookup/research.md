<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Phase 0 Research: Scheduled Message Lookup

**Decision**: Treat the endpoint-specific OpenAPI operation as the
implementation contract. It verifies PAT access and the published schema.
The decisions below explain how the action interprets that schema. No
authenticated request was made.

**Rationale**: The operation describes a single reservation's schedule
and provides exact response and row fields. Prefer those endpoint-specific
details over generic API guidance. Fail closed on responses that
contradict the contract (spec 005 FR-003, spec 005 FR-005).

**Alternatives considered**: Reject extrapolating from the MCP tool,
sent-message endpoint, or generic pagination, and reject probing the
reservation or trying other accounts. This keeps the action read-only and
limits it to one request on the selected account.

## Confirmed by the Public REST Reference

The [operation page][operation] and its [machine-readable node][node] are
for `GET https://public.api.hospitable.com/v2/reservations/{identifier}/scheduled-messages`.
The operation specifies `message:read` or **`pat:read` for PATs** and
Bearer authentication. The required path argument is a string, accepting
UUID or reservation code; Home Assistant intentionally accepts only UUID
or an eligible sensor (spec 005 FR-001, spec 005 FR-002). The [owner's
comment][owner] agrees. This is published access, not tested access.

HTTP 200 is JSON with an object containing `data: ScheduledMessage[]`.
The schema does not mark `data` required or document paging metadata.
The published row properties are:

| Property | REST type | Marked required | Relevant meaning |
| --- | --- | --- | --- |
| `id` | string | Yes | Opaque provider scheduled-message identifier |
| `scheduled_for` | date-time string | Yes | Scheduled instant in reservation-local timezone |
| `sent_at` | date-time string or null | No | Null until the message actually leaves Hospitable |
| `cancelled_at` | date-time string or null | No | Cancellation instant; restoring resets it to null |
| `timezone` | string | Yes | IANA reservation-local zone, with UTC fallback |
| `failed` | boolean | Yes | True when the message could not be produced |
| `reservation_code` | string or null | No | Provider reservation code |
| `title` | string or null | No | Rule display name |
| `message` | string or null | No | Resolved guest message body; null when cancelled |
| `rule` | object or null | No | Describes a rule: `uuid` (UUID string), `name` and `event` (strings) |

Rows include previously sent and cancelled messages. There is no
documented `status` enum. The documented body and all other contextual
fields must be discarded, along with any unfamiliar provider fields
(spec 005 FR-006). The 404 has only a generic “Not Found” description;
the published node does not resolve its body schema.

## Interpretations for Implementation

1. **Completeness (spec 005 FR-003, spec 005 FR-005)**: Treat one
   documented `data` array as complete. Unlike the [general pagination
   guide][pagination], the operation lists neither page parameters nor
   paging metadata. Require an explicit array even though the provider
   schema does not mark it required. Do not probe for another page.
   If the response indicates partial content, truncation, or more rows,
   fail without returning any entries.
2. **Empty vs. missing vs. denied (spec 005 FR-005)**: A valid 200 is
   `found: true` even for an empty input or filtered array. Map HTTP
   404 from this endpoint to `found: false` **within the selected
   account**, not as a statement of global nonexistence. No body
   discriminator is required or documented. 401, 403, 429 and other
   failures stay actionable errors; the [general HTTP guide][http] does
   not override endpoint-specific semantics.
3. **Pending (spec 005 FR-003)**: Treat omitted and explicit null
   `sent_at` and `cancelled_at` alike because the fields are optional
   and nullable. A row qualifies only when both are absent or null,
   `failed` is the boolean `false`, and its scheduled instant is
   strictly after the cutoff. Never infer state from message text.
4. **Time (spec 005 FR-003, spec 005 FR-004)**: Require a valid
   offset-bearing OpenAPI `date-time` (RFC 3339), including `Z`.
   Compare instants, not strings or local clock readings. The documented
   `timezone` describes the reservation zone; it is not a fallback
   for an invalid or offset-less timestamp. Return an ISO 8601 time
   that represents the same instant.
5. **Identity (spec 005 FR-004)**: The operation describes `id` as the
   opaque identifier for the scheduled-message resource. Adopt that
   identity as-is; do not derive, trim, or convert IDs. The plan assumes
   Hospitable reuses its resource ID for the same unchanged message,
   based on the provider's documented use of this ID to address that
   resource. OpenAPI does not separately promise cross-read stability,
   and none was measured live. The implementation guarantees verbatim
   preservation and tests repeat reads with unchanged fixture IDs; it
   does not fabricate stability if the upstream ID changes. The accepted
   documentation-based gate does not require a live probe.

[operation]: https://developer.hospitable.com/docs/public-api-docs/090ab8363c6ea-list-reservation-scheduled-messages
[node]: https://developer.hospitable.com/api/v1/projects/cHJqOjI1MDgxOA/nodes/090ab8363c6ea-list-reservation-scheduled-messages
[pagination]: https://developer.hospitable.com/docs/public-api-docs/dbc4b7ed7eb1b-pagination
[http]: https://developer.hospitable.com/docs/public-api-docs/6a0626f943b78-http-responses
[owner]: https://github.com/tykeal/homeassistant-hospitable/issues/217#issuecomment-8098545324
