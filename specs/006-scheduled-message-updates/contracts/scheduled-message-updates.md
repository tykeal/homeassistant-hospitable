<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Scheduled Message Update Contracts

## Home Assistant actions

| Action | Required fields | Optional field | On success |
| --- | --- | --- | --- |
| `hospitable.edit_scheduled_message` | `scheduled_message_id`, `message` | `config_entry_id` | No response data (`SupportsResponse.NONE`) |
| `hospitable.reschedule_scheduled_message` | `scheduled_message_id`, `reservation_uuid`, `new_send_time` | `config_entry_id` | No response data (`SupportsResponse.NONE`) |

- Use the ID from `hospitable.get_scheduled_messages` without trimming or
  parsing it. Both ID and replacement text must be nonblank strings.
  Reject all extra fields, including `send_now`, with safe guidance
  that does not interpolate supplied values or arbitrary extra keys.
- For reschedule use `reservation_uuid` from the same lookup and its
  `scheduled_message_id`. Use `YYYY-MM-DD HH:mm` in the reservation's
  local time, without seconds, offset or zone. Reject repeated/skipped
  times; choose an unambiguous future minute. A zone that cannot be
  verified (including an ambiguous provider `UTC`) means no update.
- Use the sole loaded account by default. With multiple accounts,
  choose the same account as the lookup. Reject invalid or unloaded
  selections without HTTP; services are removed after last unload.
- Action descriptions and field help explain the lookup linkage,
  account picker, time grammar and single-field effect. Neither
  action sends immediately. Edit does not accept a reservation ID or
  schedule field; reschedule does not accept text.

## REST boundary

Both actions make at most one authenticated `PATCH
/v2/scheduled-messages/{id}`. Encode the opaque ID as one UTF-8 URI
segment, including reserved separators, percent and dot-only segments.
Request JSON is exactly `{"message": "<caller text>"}` for edit, or
`{"scheduled_for": "YYYY-MM-DD HH:mm"}` for reschedule. Omit all other
keys; do not follow redirects or use a retry-capable write path.

Reschedule uses one `GET /v2/reservations/{identifier}/scheduled-messages`
with the caller's validated reservation UUID on the same account.
Require a complete, typed schedule and a single exact, pending match
with verified zone. See [data model](../data-model.md#reschedule-validation).
No extra reads for edit or after either PATCH.

### Confirmation

Only a 200 JSON object containing a `data` object can confirm the call.
Require exact ID and a valid offset-bearing `scheduled_for`, usable IANA
`timezone`, boolean `failed: false`, and no sent/cancelled timestamp
(optional fields may be absent or null). A valid instant must still be
future at confirmation. Ignore unrelated optional provider metadata.

- **Edit**: `data.message` must be a string identical to the original
  input, by exact string equality. The documented echo is resolved
  text; absent, null, normalized or otherwise different content does
  not prove the change. Do not expose it or attempt another call.
- **Reschedule**: `data.scheduled_for` must represent the requested
  instant, compared in UTC, and `data.timezone` must agree with the
  verified preflight zone (exact key; do not guess alias equivalence).
  `data.message` is not consulted. A different valid timestamp offset
  that represents the same instant is not by itself a mismatch.

The omitted field is preserved by the documented PATCH contract, not
independently verified by the action. Test this with a synthetic
provider that preserves omitted fields and leaves adjacent messages alone.

### Safe error mapping

| Evidence | Outcome and caller guidance |
| --- | --- |
| Invalid input, selection or local time; preflight unavailable, malformed, contradictory or missing authoritative facts | No update submitted. Correct the fields, check the selected account and lookup IDs, choose a valid local minute, or check the reservation's schedule as appropriate. |
| Positive preflight evidence of sent, cancelled, failed or past due | Not editable; no update submitted. Select a pending message. |
| PATCH 400 | Validation rejection. Check the inputs and pending schedule; do not infer a message state. |
| PATCH 404 | Not found in the selected account or no longer available for editing. Check the account and look up the pending schedule again. |
| 401 (either leg) | Token rejected; start existing reauth for the selected entry only. Preflight guidance also says no update submitted. |
| 403 (either leg) | Access or capability denied; check access. Never reauth or switch accounts. Use only recognized scope signals internally. |
| 429 (either leg), or call blocked by cooldown | Report safe remaining wait, rounded up to whole seconds. Preflight or admission failure states no update submitted. No remote calls from a locally blocked invocation. |
| Timeout/connection loss once dispatched, 5xx, unexpected status (including 3xx/other 2xx), or invalid/mismatched 200 | Indeterminate. Check the message in Hospitable before deciding whether to invoke the action again. Do not say that no change occurred. |

On 429 prefer a valid finite nonnegative `Retry-After` delay or valid
HTTP date at or after now. Otherwise use usable upstream reset guidance
under the existing epoch-seconds `X-RateLimit-Reset` convention (finite
and not expired); do not infer timing from unsupported headers. If
neither is usable, jitter in the upper half of the existing exponential
backoff window capped at 300 seconds. Convert to an entry-scoped
monotonic deadline and never shorten an active wait. Reset the fallback
streak on a valid non-throttled completion of the user operation; an
intermediate successful preflight does not reset a PATCH throttle
streak. Never sleep, replay, or schedule a follow-up. Check admission at
each leg so a new cooldown during preflight prevents dispatch.

Failures are actionable Home Assistant errors with no raw exception
chain. Do not log raw IDs, URLs, provider payloads, text or tokens, or
persist them in diagnostics or entity state. Verify this at the service
validation and HTTP logging boundaries, including failure paths.
