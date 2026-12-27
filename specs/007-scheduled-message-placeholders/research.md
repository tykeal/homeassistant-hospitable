<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Phase 0 Research: Scheduled Message Placeholders

## REST scope and remaining concurrency risk

**Decision**: Use the official Hospitable OpenAPI GET `090ab8363c6ea`
and PATCH `00c01c34a4d45` as recorded in
[spec 005 research](../005-scheduled-message-lookup/research.md) and
[spec 006 research](../006-scheduled-message-updates/research.md). Use
`pat:read` for one reservation-scoped schedule GET and `pat:write` for
one PATCH addressed by the selected opaque ID. Send only `message`.
No authenticated provider probe was made.

**Rationale**: The GET returns the documented unpaginated schedule,
including ineligible history, and an optional resolved `message`.
Account authorization, reservation UUID path scope and a unique
matching row establish membership for this operation; the optional
reservation code or rule object is not a second scope check. PATCH
documents preserving omitted fields and returns the scheduled message
on HTTP 200. The operations document no conditional or versioned PATCH
(no revision token or `If-Match` contract), atomic read/modify/write,
or guarantee that the target remains pending between requests. A
concurrent edit can be overwritten, or a state/time change can affect
what the provider accepts or returns. Matching ID, body, pending state
and original future instant are evidence about the reply, not proof
that concurrent changes were preserved or that the message remains
unchanged afterward.

[Hospitable's manual-edit support article][manual-edit] describes
detachment from the messaging rule and reservation details for
manually edited scheduled messages. The public PATCH contract does
not promise continuing rule/reservation synchronization or establish
whether API edits have the same detachment behavior. Document the
uncertainty; neither promise synchronization nor claim API detachment.

**Alternatives considered**: No speculative conditional header,
read-back, additional reservation/rule lookup, retry, cross-account
fallback, cancel/recreate or send. No documented contract closes the
race within scope. Escalate this residual risk and the synchronization
unknown to the PM before implementation; no additional research gate
can be resolved by assuming behavior or making a live call.

## Typed schedule evidence and optional bodies

**Decision**: Use explicit metadata-only and body-aware decode modes in
`api/scheduled_messages.py`. Keep row metadata first and separate from
the optional body. Preserve the legacy API client method by default;
give the opted-in reader and private update preflight a body-aware
path. Represent absent/null, exact strings and invalid type distinctly.

**Rationale**: The current `_decode` checks the envelope and partial
markers and parses every row (including terminal rows) through
`parse_schedule_row`, which discards all body/context fields. That is
why malformed `message` cannot currently break the default lookup.
Retain that path and cutoff/ordering. In body-aware mode, validate
all metadata before selecting, then apply body policy only where the
action needs it: eligible rows for opted-in lookup and marker search,
only the selected row for an explicit ID. Check the chosen ID's count
across the whole validated schedule before admitting even a marker
match; filtering first could conceal a terminal duplicate. Reject
partial indicators and invalid metadata before making any choice.
Use the existing schedule executor for JSON and timezone validation.

**Alternatives considered**: Do not require every body to be valid at
decode time, treat malformed as null, accept a partial match, use the
first duplicate, fetch an extra page or extract bodies from a
template or sent-message history.

## Literal edit and confirmation

**Decision**: Enumerate literal, case-sensitive spans against the
original, advancing by one character after each hit to detect
self-overlap. Each requested marker must occur. Sort spans by start,
reject intersections (not adjacency), then build the result with one
join of untouched slices and exact values. Reject a blank result.
Give the text-only write a replacement-specific expected-original
instant, separate from existing edit/reschedule confirmation variants.

**Rationale**: Sequential replacement rescans inserted values; typical
regex alternation and non-overlapping searches can miss intersections.
`api/write_client.py` currently calls `confirmed_time` and checks a
fresh UTC clock after awaiting the decoder, but `EditConfirmation`
checks text, not the former time. Require the original offset-aware
instant as well as existing pending-state and body checks. Normalize
for instant equality, not provider spelling or wall time. Python
`datetime.fromisoformat` alone discards precision beyond six
fractional digits: preserve exact instant evidence for replacement
comparisons rather than silently equating distinct instants. Leave
legacy timestamp formatting and existing edit/reschedule semantics
alone. Use textual `UTC` as valid metadata here; no civil-time
arithmetic depends on knowing a particular reservation zone.

**Alternatives considered**: No regex replacement, normalization,
template expansion, string comparison of timestamps or inference
from a generic PATCH rejection.

## Home Assistant validation and privacy

**Decision**: Register both schemas as `probatio.Schema` around a
whole-input callable, following the existing edit schema's safe
pattern. Return fixed `ServiceValidationError` guidance from that
callable instead of a `probatio.Invalid` with a raw input path. Accept
native pair arrays with text leaves. Use a boolean lookup selector
and an object/YAML selector for pair data, with contract examples for
both shapes and lookup response variables.

**Rationale**: Both actions are called through the registry in
`actions/__init__.py`. The current lookup mapping schema can produce
`probatio.Invalid`. Home Assistant 2026.12.3
`ServiceRegistry.async_call` calls the registered schema first and logs
raw service data at debug **only in its `probatio.Invalid` catch**,
before any action handler runs. A fixed `ServiceValidationError` at
the schema boundary bypasses that particular debug log.
The callable must reject arbitrary keys, keys of the wrong type,
bad types and unsupported shapes without echoing keys or values.
Use strict boolean and string checks, no `cv.boolean` or `cv.string`
coercion. Validate outbound text can encode as UTF-8 without
changing it. Keep the existing lookup sensor targeting and
allowlist in `actions/response.py`; only an explicit opt-in projects
the body. Home Assistant's traces and service events are a separate
framework boundary, not an integration redaction guarantee.

The public HA [object selector][selector] supports a YAML editor with
arbitrary input when unconfigured; backend validation defines the two
array shapes, not selector configuration. HA
[template result parsing][templates] can turn a numeric-looking scalar
into a number, even when a filter produced text internally. Keep string
leaves inside a native collection for templated values and IDs, and use
HA [action response data][responses] to carry the metadata-only ID.

**Alternatives considered**: Handler-only validation, a permissive
extra-field policy, built-in mapping error paths and raw cause
chaining all risk exposure or silent acceptance. Do not provide
text as a default response, require callers to inspect it to get an
ID, or coerce numeric values into strings.

## Loaded runtime, admission and error handling

**Decision**: Use `bind_schedule_update` and the private
`ScheduleUpdateTransport` for replacement preflight and PATCH, with
the same loaded runtime and `ScheduleCooldown` used by edit and
reschedule. Keep standalone lookup GET-only with a separate per-entry
read cooldown shared by omitted, false and true. For all three modes
check its deadline before preparation and again after awaited
authentication, immediately before dispatch. On 429 extend the
deadline using valid `Retry-After`, then usable reset guidance, then
bounded jitter. Preserve lookup targeting, error categories and
response shape. Apply the request-local logging shield to its GET.

**Rationale**: `actions/helpers.py` pins entry, runtime and token;
its `admit` rejects an unload or replacement. The update transport
checks its monotonic deadline both before preparation and again
after awaited authentication, immediately before sending. Compose
entry admission with a fresh UTC check on PATCH after all awaited
preparation; check UTC again after awaited confirmation decoding.
Use `Retry-After`, usable reset guidance, then bounded jitter; a
successful preflight must not reset the update streak. An active
deadline survives a concurrent completion. Keep 401 reauth scoped to
the selected entry without replay; 403 is access/capability, never
reauth. A failed schedule GET or PATCH preparation/admission failure
means no write was submitted. After PATCH dispatch, distinguish
definite rejections from indeterminate failures such as transport loss
or a contradictory confirmation. Raise safe errors
after leaving exception handlers; `from None` alone only hides
display of `__context__`. Keep text out of object representations,
and suppress request-local HTTP records without silencing unrelated
traffic.

**Alternatives considered**: Do not reuse the generic retrying GET
or normal write transport, bypass a cooldown with a new client, alter
standalone lookup semantics by merging cooldown domains, store a
body cache, or hold an in-process lock and describe it as upstream
atomicity. Use the existing Python 3.14, `httpx2`, `probatio` and
`pytest-homeassistant` stack; mock all provider I/O using `respx`
with its pytest plugin disabled.

[manual-edit]: https://help.hospitable.com/en/articles/9749323-editing-scheduled-message
[selector]: https://www.home-assistant.io/docs/blueprint/selectors/#object-selector
[templates]: https://www.home-assistant.io/docs/templating/types/#what-type-does-my-template-return
[responses]: https://www.home-assistant.io/docs/automation/action/#action-response-data
