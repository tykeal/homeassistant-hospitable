<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Phase 0 Research: Scheduled Message Updates

## REST contract and identifier

**Decision**: Follow the [official PATCH export][patch] and [schedule
export][schedule], not the MCP wrapper. The [#219 comment][edit] and
[#218 comment][move] agree on scope and fields. Verified from public
documentation only; no account or API calls.

**Rationale**: The PATCH path is `/v2/scheduled-messages/{id}`. The
operation documents `pat:write` for PATs, preserving omitted fields,
`scheduled_for` in reservation-local `Y-m-d H:i`, HTTP 200 with
`data: ScheduledMessage`, and 400/404 without public error detail
schemas. The list uses `pat:read`, returns one reservation's schedule
including previously sent or cancelled rows, and has no documented
pagination. Existing token setup already covers these scopes.
Keep the lookup ID verbatim in memory and percent-encode UTF-8 once as
one URI segment in the client. The installed HTTP client normalizes
literal dot segments: encode dot-only IDs explicitly as `%2E` or
`%2E%2E`. Verify the actual request's raw path; do not follow redirects
or guess alternative encodings if the provider rejects the identifier.

**Alternatives considered**: No combined action, UUID coercion, trimming,
URL joining of raw IDs, query/body ID substitution, cancel/recreate,
immediate send, or reuse of the tolerant outbound POST confirmation.

## Current pending state

**Decision**: Use one targeted schedule GET for reschedule. Spec 005's
`_parse_row` validates `timezone` and currently discards it. Extend the
internal `ScheduledMessage` dataclass with `timezone: str` and populate
that field from the validated row in `_parse_row`. Leave the public
lookup projection unchanged. Pass the exact matched row's verified
zone through reschedule to PATCH confirmation.

**Rationale**: Reservation-scoped listing establishes membership if
exactly one row has the supplied ID. Reuse strict complete-list decoding
and spec 005's pending semantics (null/absent terminal dates, `failed`
false and old instant strictly future). Recheck both old and requested
instants at write admission. A race between GET and PATCH remains:
the provider is the authority at submission and publishes no
conditional-update or terminal-state error discriminator. Edit has no
reservation UUID, so it uses direct PATCH without discovery.

**Alternatives considered**: No cache as proof, searching schedules or
accounts, reading unrelated resources, guessing state from error text,
or asserting atomicity from preflight.

## Reservation zone provenance

**Decision**: Trust a usable, non-fallback IANA zone from the exact
schedule row when its reported scheduled timestamp offset agrees with
that zone at the old instant. Treat literal `UTC` as unverified and
fail closed; the published schedule contract cannot distinguish this
fallback from a real reservation configured with `UTC`.

**Rationale**: The [schedule export][schedule] explicitly defines the
field as the reservation-local IANA zone with a `UTC` fallback when
no reservation/property zone could be resolved. The [reservation
schema][reservation] has offset-bearing times but no authoritative
IANA field or provenance flag. The separate [property
schema][property] gives `+0200` as its `timezone` example, not an IANA
zone contract. Neither a fixed offset (even zero), agreement between
offsets, nor HA/property display overrides can establish the actual
civil-time rules. The documented fallback is literal `UTC`, not all
zero-offset IANA names.

**Alternatives considered**: Do not replace fallback UTC with an inferred
zone or add extra lookup calls or input fields. A provably real
reservation using the literal `UTC` cannot be handled on this evidence;
the action explains it could not verify the zone and submitted no
update. This is a fail-closed limitation explicitly allowed by spec
006 FR-007, not a requirement for live verification.

## Confirmation and transport outcomes

**Decision**: Require a typed HTTP 200 confirmation for the exact ID
and verify the changed field, without reading back or reissuing PATCH.

**Rationale**: The OpenAPI calls the echoed `message` the *resolved*
body that will be sent, not the raw stored override. For edit, compare
the transient echo exactly to the supplied text. An absent, null,
transformed, or different echo cannot prove the requested change and
is indeterminate; never normalize or expose either string. For
reschedule, the returned timestamp must denote the requested instant
under the verified zone; no dependence on the optional text echo.
Validate the required metadata and pending evidence as described in
the [contract](contracts/scheduled-message-updates.md). Unchanged other
fields follow from the documented PATCH omission semantics; the action
does not obtain an extra snapshot to prove them.

**Alternatives considered**: HTTP status alone or a matching ID is too
weak; trust neither a generic rejection as proof of terminal state nor
a timeout as proof no change occurred. Report unavailable preflight
separately from an indeterminate write. Do not infer whether a
particular literal will be rendered differently without provider evidence.

## Cooldown and test stack

**Decision**: Reuse the schedule cooldown pattern for both update
actions, attached to the loaded entry and applied before any remote work.
Honor valid `Retry-After` or usable reset guidance for these operations,
otherwise use existing bounded exponential backoff with jitter to
set an admission deadline, not to sleep and retry.

**Rationale**: A 429 can occur on either leg. An entry-scoped monotonic
deadline isolates accounts, does not shorten a known provider wait and
needs no persistent state. Use Home Assistant's HTTP/schema stack
(`httpx2`, `probatio`) and repo `pytest-homeassistant` and `respx` with
the respx plugin disabled. Use UTC instants for comparisons and
`zoneinfo` round-trips to detect gaps and folds without guessing.

**Alternatives considered**: Do not use the separate immediate-send
quotas, common read retry loop, global cooldown, or live validation.

[patch]: https://stoplight.io/api/v1/projects/hospitable-eng/public-api-docs/nodes/V2/public.json/paths/~1scheduled-messages~1%7Bid%7D/patch?fromExportButton=true&snapshotType=http_operation
[schedule]: https://stoplight.io/api/v1/projects/hospitable-eng/public-api-docs/nodes/V2/public.json/paths/~1reservations~1%7Bidentifier%7D~1scheduled-messages/get?fromExportButton=true&snapshotType=http_operation
[reservation]: https://stoplight.io/api/v1/projects/hospitable-eng/public-api-docs/nodes/Reservation.json?fromExportButton=true
[property]: https://stoplight.io/api/v1/projects/hospitable-eng/public-api-docs/nodes/Property.json?fromExportButton=true
[edit]: https://github.com/tykeal/homeassistant-hospitable/issues/219#issuecomment-8098545282
[move]: https://github.com/tykeal/homeassistant-hospitable/issues/218#issuecomment-8098545266
