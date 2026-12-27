<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Scheduled Message Placeholder Actions

## `hospitable.get_scheduled_messages`

Response-only (`SupportsResponse.ONLY`). Use exactly one of
`reservation_uuid` or a registered Hospitable reservation-status
`entity_id`, and optionally select `config_entry_id`. `include_message`
is an optional boolean, default `false`. Unknown fields or malformed
inputs fail with sanitized action guidance.

The [spec 005 response](../../005-scheduled-message-lookup/contracts/scheduled-messages.md)
remains `reservation_uuid`, `found` and `messages` with `id` and
`scheduled_send_time` per eligible item. With `include_message: true`,
add only `message` per eligible item: exact resolved text, or `null`
if absent/null. An eligible non-text, non-null body fails the opted-in
lookup as a whole; it does not affect metadata-only lookup. Do not
inspect ineligible bodies or change grouping, ordering, `found: false`,
empty or error semantics.

Omitted, `false` and `true` all share the selected account's standalone
read cooldown. Changing `include_message` cannot bypass it. That cooldown
is separate from schedule updates, and other loaded accounts are unaffected.

## `hospitable.replace_scheduled_message_placeholders`

No response data (`SupportsResponse.NONE`). No immediate send,
reschedule, cancellation, restore or creation.

| Field | Contract |
| --- | --- |
| `reservation_uuid` | Required strict UUID text, normally from the lookup result. No sensor, confirmation code or coercion. |
| `config_entry_id` | Optional loaded Hospitable entry. Omit only for the sole loaded account; if supplied, use exactly that account. Same selection as the lookup. |
| `scheduled_message_id` | Optional exact opaque, nonblank text from the scoped schedule. Missing selects marker targeting; null or invalid never does. |
| `replacements` | Required one `[marker, value]` or a nonempty list of two-element pairs. All leaves are strings. Markers must be nonblank and unique; values may be empty. No trimming or coercion. |

No unsupported fields. The whole-input schema rejects incorrect types
and shapes before account binding or requests. Errors give fixed field
guidance, never caller-supplied values or arbitrary field names.

### YAML input

Synthetic Developer Tools **Actions** examples, usable against mocked
schedules. Use YAML mode or the replacements object editor, not a
quoted string containing YAML. Quote numeric-looking text values and
IDs. These sample values are not access codes.

```yaml
action: hospitable.replace_scheduled_message_placeholders
data:
  reservation_uuid: "11111111-2222-4333-8444-555555555555"
  scheduled_message_id: "mock-scheduled-message"
  replacements: ["<ITEM>", "000_SAMPLE"]
```

```yaml
action: hospitable.replace_scheduled_message_placeholders
data:
  reservation_uuid: "11111111-2222-4333-8444-555555555555"
  replacements:
    - ["<ITEM>", "sample"]
    - ["<EXTRA>", ""]
```

In a script, capture only the lookup metadata and explicitly select
the intended row. This example's fixture has exactly one eligible
row; do not use the first row as a targeting heuristic in a real
multi-message schedule. The native templated `data` mapping keeps an
opaque numeric-looking ID and pair values as text leaves.

```yaml
- action: hospitable.get_scheduled_messages
  data:
    reservation_uuid: "11111111-2222-4333-8444-555555555555"
  response_variable: schedule
- if:
    - condition: template
      value_template: "{{ schedule.found and schedule.messages | count == 1 }}"
  then:
    - action: hospitable.replace_scheduled_message_placeholders
      data: >-
        {{ {
          "reservation_uuid": schedule.reservation_uuid,
          "scheduled_message_id": schedule.messages[0].id,
          "replacements": [["<ITEM>", "000_SAMPLE"]]
        } }}
```

If using multiple accounts, pin the same `config_entry_id` in both
actions (include it in the templated mapping for the second action).
Never share traces containing private inputs or opted-in messages:
Home Assistant can retain them even though the integration does not
log or persist them.

### Selection and REST effects

One authenticated `GET /v2/reservations/{identifier}/scheduled-messages`
checks the complete schedule under the selected account. With an ID,
admit only that pending future row if its ID is unique in the entire
schedule and its readable body contains all markers. Otherwise require
readable bodies for all eligible rows, exactly one all-marker match,
and a unique ID over all rows. No fallback after an explicit miss.
Replace every literal case-sensitive occurrence in the original.
Reject intersecting spans, including self-overlap, or a blank result.
Adjacent spans are valid; inserted text is not scanned.

Attempt at most one `PATCH /v2/scheduled-messages/{id}` with the ID
encoded once as one path segment and JSON containing only `message`.
No retries, redirects, read-back, additional scope checks or
background work. Confirm only with an HTTP 200 typed pending row
matching the ID, exact resulting text and original send instant,
which must remain future when assessed. The scoped read precedes the
write but does not lock or version it. Do not rely on API edits
continuing to track reservation or rule changes; the public API does
not document that behavior.

The preflight GET and PATCH share the selected account's update cooldown
with [spec 006 edit and reschedule](../../006-scheduled-message-updates/contracts/scheduled-message-updates.md).
Neither uses the standalone lookup's read cooldown. Check the applicable
cooldown before request preparation and again after awaited authentication,
before dispatch. If the update cooldown starts between the GET and PATCH,
submit no update. Other loaded accounts remain independent.

### Error guidance

Every failure before PATCH dispatch must state **no update submitted** and
attempt zero writes. This includes invalid input, account binding failure,
an unusable schedule read, selection or replacement preparation failure,
and failed admission (for example, stale runtime, cooldown, or a due
message). This is distinct from a dispatched PATCH that was rejected or
whose outcome could not be confirmed.

| Outcome | Caller guidance |
| --- | --- |
| Local validation, unavailable account/target or failed schedule check | No update submitted. Check the account, reservation, fields or a fresh lookup ID, as appropriate. |
| No match, ambiguity or unreadable eligible body | No update submitted. Check reservation and markers for no match; specify a fresh lookup ID or unique markers for ambiguity. If body evidence cannot be read, check the relevant scheduled message in Hospitable. |
| Missing marker, overlap, duplicate target ID, due time, or blank output | No update submitted. Check the selected schedule or provide non-overlapping markers that leave a nonblank body. |
| Credential rejected (401) or access/capability denied (403) | Reauthenticate only the selected entry on credential rejection; for denial, check account access instead. Report whether rejection occurred on the read (no update submitted) or the dispatched write. |
| Rate limited (429) or local cooldown | Give safe remaining wait for the selected account. No write on read throttle or local admission failure; if the write was dispatched and rate limited, state that it was rejected. Never replay. |
| Definite PATCH rejection (400/404) | Check the inputs and pending schedule in the selected account. A generic rejection is not proof of delivery or terminal state. |
| Indeterminate after dispatch | Check the message in Hospitable before another edit. Do not claim nothing changed. Includes transport loss, unexpected status and invalid, mismatched or no-longer-future confirmation. |
