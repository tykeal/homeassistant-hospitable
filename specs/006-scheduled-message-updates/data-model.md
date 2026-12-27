<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Phase 1 Data Model: Scheduled Message Updates

## Types and ownership

| Entity / proposed type | Fields and invariants |
| --- | --- |
| Loaded account | One resolved Home Assistant config entry. Owns the read client and shared schedule cooldown for that load; write client is action-only and bound to this entry's credential provider. No account search or switch after resolution. |
| `EditScheduledMessage` | Opaque `scheduled_message_id` and original nonblank `message`; strict text, no trimming or coercion. Sensitive fields omitted from `repr`. |
| `RescheduleScheduledMessage` | Same ID type, valid `reservation_uuid` and `new_send_time` (validated reservation-local minute plus original string). No text or timezone input. |
| `ScheduledMessage` (extended internal spec 005 row) | Existing exact ID, offset-aware `scheduled_for`, nullable/optional `sent_at` and `cancelled_at`, and boolean `failed`. Add required `timezone: str`, populated by `_parse_row` after the existing IANA validation; today the parser discards it. Call-local; excludes text, guest and rule data. Keep `project_scheduled_messages` unchanged and verify no public row exposes the new field. |
| Verified schedule target | Exactly one matching row from a complete GET scoped by selected account and supplied reservation UUID, pending at submission. Carries verified zone, old instant, requested UTC instant and original wall-clock string; not authorization to change any other ID. |
| PATCH input union | Text variant emits exactly `message`; time variant emits exactly `scheduled_for`. Typed client entry points take the ID separately. Retain requested UTC instant as private confirmation evidence for reschedule, not as wire data. |
| Confirmation | Strict 200 envelope and typed row metadata. Compare any required transient edit echo inside the decoder; return only confirmed completion, never the object, echo, or an outbound payload. |
| Typed failure | Reuse `HospitableError` subtypes for auth, scope/access, input rejection, not found and throttle; distinguish an unavailable preflight from indeterminate post-dispatch transport/confirmation. Internal context is a fixed endpoint template, actual status when known, and constant `[redacted]` if a provider body exists, otherwise empty; no request URL, response object, provider strings or chained cause. |
| Schedule cooldown | Per-entry monotonic deadline and capped fallback streak; shared across the schedule GET and both PATCH paths. No timestamps or counters persisted over unload; no message IDs, bodies, or history in state. |

## Reschedule validation

1. Before any HTTP: use ASCII full-match `YYYY-MM-DD HH:mm` (literal
   space, four year digits, two digits elsewhere); validate calendar
   date and clock, rejecting offsets, seconds, whitespace, invalid
   dates and `24:00`. Validate account and reservation UUID and never
   use a sensor, guessed UUID, or HA timezone override.
2. In the selected account's single complete schedule, require exactly
   one exact ID match. Zero matches mean unavailable for that reservation;
   duplicates mean the schedule cannot verify the target. Valid sent or
   cancelled times, `failed == true`, or a scheduled instant at or before
   now are positive non-editable evidence. Absent optional terminal dates
   are equivalent to null as in [spec 005](../005-scheduled-message-lookup/research.md).
3. Require a usable non-fallback IANA zone and consistent local offset
   evidence as in [research](research.md#reservation-zone-provenance).
   Load `ZoneInfo` using the HA executor. For `fold=0` and `fold=1`, convert
   the local value to UTC and back; retain candidates that round-trip
   to the exact local date and time. Deduplicate by UTC instant. Zero
   candidates means a gap; two means a fold; conversion overflow or
   other unrepresentable values fail closed.
4. As the final non-awaiting admission check before invoking PATCH
   transport (after token and timezone work), compare both the requested
   UTC instant and the old scheduled instant to the current UTC instant.
   Equality is not future. Recheck entry usability and cooldown across
   awaited work; never silently select a different entry. Send the
   original validated wall-clock minute unchanged.

## Call states

`Received → Validated → Account selected → Ready for PATCH` for edit;
reschedule adds `Preflight → Verified target` before `Ready for PATCH`.
Any exit before dispatch reports no update submitted. After dispatch:
`Confirmed`, `Rejected` (with documented or definitive evidence), or
`Indeterminate`. Cooldown is orthogonal: 429 updates the entry's deadline
and returns a failure; a call during cooldown exits before HTTP. Requests
already in flight are not replayed or cancelled based on cooldown.
No terminal state transitions back to submission. A user may independently
invoke the action again after following the error guidance.
