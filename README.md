<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Hospitable for Home Assistant

Hospitable is a Home Assistant custom integration for the Hospitable
Public API v2. It lets you select properties, then creates sensor
entities for reservation state, property details, tasks, messaging
state, and aggregate calendar availability. It also exposes six
services for looking up data on demand and for sending a guest message.

**Polling is strictly read-only.** The only request this integration
ever makes that is not a `GET` is the `POST` behind the
`hospitable.send_message` service, and that happens only when you
explicitly call it. No automatic behaviour writes anything to your
Hospitable account.

The integration uses Hospitable Personal Access Tokens. Public API
access requires a paid Hospitable plan; Essentials plans are excluded.
The token needs read **and** write permissions. A Personal Access Token
created with both successfully sends a message (confirmed by the
maintainer's manual end-to-end validation against his own account on
2026-08-13/14, not by an automated test).

## Installation

Hospitable requires Home Assistant 2026.11.0 or later.

### HACS custom repository

1. In Home Assistant, open HACS.
2. Go to **Integrations**.
3. Open the menu, choose **Custom repositories**, and add:
   `https://github.com/tykeal/homeassistant-hospitable`
4. Select category **Integration**.
5. Install **Hospitable** and restart Home Assistant.
6. Add the integration from **Settings > Devices & services**.

### Manual installation

1. Copy `custom_components/hospitable/` from this repository into your
   Home Assistant `custom_components/` directory.
2. Restart Home Assistant.
3. Add the integration from **Settings > Devices & services**.

## Configuration

Setup asks for a Hospitable Personal Access Token, fetches the account's
properties, and requires at least one property selection. If the account
has no properties, setup aborts instead of creating an empty entry.

Options are available after setup:

| Option key | UI label | Default | Floor or range | Notes |
| --- | --- | --- | --- | --- |
| `selected_properties` | Properties | `[]` | At least one | Selected property ids are polled. Deselected properties keep their entity ids and history, but stop polling and become unavailable. |
| `reservation_interval_minutes` | Reservation polling interval (minutes) | `5` | Minimum `1` | Drives reservation status, next arrival, next departure, and upcoming reservation data. |
| `property_interval_minutes` | Property polling interval (minutes) | `60` | Minimum `15` | Drives property details and calendar availability. |
| `lookback_days` | Lookback days | `90` | `7` to `365` | Shortening the lookback can hide long in-progress stays and make an occupied property look like it has no reservation. |
| `lookahead_days` | Lookahead days | `90` | `1` to `730` | Widening the window can increase reservation pages per poll. |
| `guest_contact_details` | Include guest contact details | `false` | On or off | **Privacy opt-in.** Off by default. When on, the reservation status entity gains `guest_email` and `guest_phone_numbers`, and the lookup services return `email` and `phone_numbers` in their responses. Anyone who can read a dashboard or write a template on this Home Assistant instance can then read them. Guest first name, last name, location and language are always exposed; guest attributes are never written to the recorder database. |
| `awaiting_host_reply` | Track awaiting host reply | `false` | On or off | **API cost opt-in.** Off by default. When on, each reservation poll makes one extra request per property to read that property's message thread; a 13-property account adds roughly 13 requests per cycle. See [Rate limits](#rate-limits) — this consumes per-reservation budget that sending a message may also need. |
| `poll_tasks` | Poll Hospitable tasks | `false` | On or off | **API cost opt-in.** Off for new setups; setups created before this option existed are migrated with it on, so their task sensors carry on unchanged. When on, the next-task and task-count sensors are created and tasks are polled at one request per selected property per poll, 960 requests/day for ten properties at the default interval (see [Request economy](#request-economy)). Turning it off stops the task requests and removes the task sensors; turning it back on recreates them with the same unique ids. Their entity ids are generated afresh from the property name, so an entity id or name you customised must be reapplied, and a renamed property gives new entity ids. |
| `task_interval_minutes` | Task polling interval (minutes) | `15` | Minimum `5` | Used only when `poll_tasks` is on. Drives the next-task and task-count sensors. Costs one request per selected property per poll, so the cost scales with how many properties you selected. |
| `task_window_days` | Task window (days) | `14` | `1` to `730` | Used only when `poll_tasks` is on. How many days ahead tasks are fetched, counting from today. Tasks are never fetched backwards. Hospitable rejects a window ending more than three years ahead. |
| `timezone_overrides` | Property timezone overrides | `{}` | IANA timezone names | Stored as a mapping by property id. Blank submitted values remove an override. |

### Token expiry

Hospitable Personal Access Tokens expire one year after they are
created and cannot be renewed automatically. The integration reads the
expiry date from the token and, 30 days before it, raises a
**Settings > System > Repairs** issue titled "Hospitable token expires
on" followed by the date. The issue becomes an error once the date has passed, and
the integration then stops updating until a new token is entered.

To renew:

1. Sign in at my.hospitable.com and open **Apps > API access > Access
   tokens**.
2. Create a new Personal Access Token for the same account, with the
   same permissions as the current one, and copy it.
3. Open the repair issue and select **Submit**. Home Assistant starts
   re-authentication; open **Settings > Devices & services**, select
   **Reconfigure** on the Hospitable entry marked as needing
   attention, and paste the new token.

The new token must belong to the same Hospitable account. The issue
clears as soon as it is accepted; the old token can then be deleted in
Hospitable. The expiry is read on a best-effort basis because
Hospitable does not document the token format (spec 001 OQ-007). If it
cannot be read, no early warning appears and the integration asks for
re-authentication only once Hospitable rejects the token. Only the
expiry date is ever shown or logged, never the token.

## Entities

Each selected or previously selected property has one Home Assistant
device. Entity unique ids derive from the Hospitable account namespace,
the property id, and the entity key, not from the display name.

| Entity | Key | Classification | State | Main attributes |
| --- | --- | --- | --- | --- |
| Reservation status | `reservation_status` | Enum | `no_reservation`, `awaiting_checkin`, `occupied`, `checked_out`, `pending_request`, `checkpoint`, `cancelled`, `not_accepted`, `unknown` | `reservation_id`, `arrival_date`, `departure_date`, `nights`, `scheduled_checkin`, `scheduled_checkout`, guest counts, `booking_channel`, `channel_confirmation`, `booking_date`, `stay_type`, `status_sub_category`, `upcoming_reservations` |
| Next arrival | `next_arrival` | Timestamp | Soonest future active check-in instant, or no value | None |
| Next departure | `next_departure` | Timestamp | Soonest future active check-out instant, or no value | None |
| Upcoming reservations | `upcoming_reservations` | Measurement state class | Count of forthcoming reservations | None |
| Property info | `property_info` | Diagnostic entity category | Current property display name, or no value | `property_id`, `address`, `checkin_time`, `checkout_time`, `max_guests`, `effective_timezone`, `timezone_source`, `listings`, `listings_available` |
| Availability | `availability` | Enum | `available`, `booked`, `unknown` | `nightly_rate`, `currency`, `min_stay`, `closed_for_checkin`, `closed_for_checkout`, `forward_window` |
| Next task | `next_task` | Timestamp | Start instant of the soonest task in the window, or no value | `task_id`, `task_type`, `service_type`, `service_id`, `start_date`, `end_date`, `progress_status`, `assignment_status`, `assignment_updated_at`; created only when the `poll_tasks` option is on |
| Task count | `task_count` | Measurement state class | Number of tasks in the configured window | `pending_count`, `in_progress_count`, `completed_count`, `cancelled_count`; created only when the `poll_tasks` option is on |
| Last message | `last_message_at` | Timestamp | Instant of the most recent message in the thread, or no value | `last_guest_message_at` |
| Awaiting host reply | `awaiting_host_reply` | Enum | `on` (guest wrote last), `off` (host wrote last) | Created only when the `awaiting_host_reply` option is on |

The four task-count buckets (`pending_count`, `in_progress_count`,
`completed_count`, `cancelled_count`) are exhaustive over Hospitable's
documented six-value `progress_status` vocabulary and therefore sum to
`task_count`. They key on `progress_status` — not `assignment_status`,
which has its own unrelated `cancelled` value.

The property-info `property_id` attribute is the value that
`get_reservations` and `get_property_info` need.

Message bodies are never stored as an entity attribute and are never
logged. The awaiting-host-reply indicator reports only *who wrote last*.
It is **not** a read receipt: the Hospitable API publishes no read
state, so it cannot tell you whether anyone has already seen a message
in the Hospitable web UI or mobile app.

Availability reads Hospitable's aggregate property calendar. It never
uses Home Assistant's `unavailable` state to mean a booked night; that
state is reserved for integration data that cannot currently be reached.

## Request economy

The integration has up to four polling coordinators:

- properties coordinator: fetches `/properties` pages at the
  `property_interval_minutes` cadence;
- reservations coordinator: fetches `/reservations` pages for selected
  property ids at the `reservation_interval_minutes` cadence;
- calendar coordinator: fetches one `/properties/{property_id}/calendar`
  response per selected property, sharing the property cadence;
- tasks coordinator, only when the `poll_tasks` option is on: fetches
  one `/tasks` request per selected property at the
  `task_interval_minutes` cadence (each request may paginate). With the
  option off it is not created and `/tasks` is never requested.

A fifth component, the message-presence fetcher, is not a coordinator
of its own. When the `awaiting_host_reply` option is on, it
piggybacks on each reservation poll and adds one message-thread read
per property per cycle, subject to a 60-second floor per reservation.

Sensor entities read shared coordinator data and issue zero upstream
requests of their own.

At defaults, the request budget is:

```text
property_polls_per_day = floor(1440 / property_interval_minutes)
calendar_polls_per_day = property_polls_per_day * selected_property_count
reservation_polls_per_day = floor(1440 / reservation_interval_minutes)
                            * batches * pages
task_polls_per_day = floor(1440 / task_interval_minutes)
                     * selected_property_count * task_pages
                     (only when poll_tasks is on; 0 otherwise)
batches     = ceil(selected_property_count / 50)
pages       = max(1, ceil(last_observed_reservation_count / 100))
task_pages  = max(1, ceil(tasks_in_window / tasks_per_page))
```

For SC-004's example of ten selected properties with no more than 500
reservations in the window, task polling off (the default for new
setups):

| Component | Arithmetic | Requests/day |
| --- | --- | --- |
| Properties | `24 * 1` page, assuming ≤100 account properties | 24 |
| Calendar | `24 * 10` selected properties | 240 |
| Reservations | `288 * 1` batch `* 5` pages | 1,440 |
| **Total** | `24 + 240 + 1,440` | **1,704** |

That is under SC-004's 2,000 requests/day ceiling, with roughly 15%
headroom.

Turning `poll_tasks` on adds one request per selected property per
task poll. With one page of tasks per property at the default
15-minute interval that is `96 * 10 = 960` requests/day, for a total
of `1,704 + 960 = 2,664`, which exceeds the SC-004 ceiling by roughly
33%. Setups created before the option existed are migrated with it on
and therefore start at this figure. A `task_interval_minutes` of `30`
brings the total to `1,704 + 480 = 2,184`, still above; at `60` it is
`1,704 + 240 = 1,944`. Turning `poll_tasks` off saves 96 requests per
selected property per day at the default interval.

If the `awaiting_host_reply` option is also on, each reservation
poll adds one message-thread read per property, subject to the
60-second per-reservation floor. At a 5-minute reservation cadence
that adds `288 * 10 = 2,880` requests/day — far beyond the ceiling
on its own, which is why the option is off by default and documented
as an API-cost opt-in.

The general formula is:

```text
daily_requests =
  floor(1440 / property_interval_minutes) * property_pages
  + floor(1440 / property_interval_minutes) * selected_property_count
  + floor(1440 / reservation_interval_minutes) * reservation_batches
    * reservation_pages
  + (if poll_tasks is on)
    floor(1440 / task_interval_minutes) * selected_property_count
    * task_pages
  + (if awaiting_host_reply is on)
    floor(1440 / max(reservation_interval_minutes, 1))
    * selected_property_count
```

The property endpoint is paginated, so accounts with more than 100
total properties add another property-list request per property poll for
each extra page. Calendar traffic scales directly with the number of
selected properties. Reservation traffic scales with the selected
property batches and the number of reservation pages in the configured
window.

A live sequential refresh measured on 2026-08-11 against a 13-property
account took 15.2 seconds total: properties 0.56 seconds, reservations
0.77 seconds, and 13 calendar fetches 13.9 seconds. That is a point-in-
time measurement, not a guarantee. It is below SC-003's 30-second
threshold even without concurrency; the integration fetches calendars
concurrently.

## Services

All services below return a response, so every call needs
`response_variable` in an automation. They accept `config_entry_id`,
which is required when multiple Hospitable accounts are loaded. When
exactly one account is loaded, it is selected by default.

**Not-found is a return value, not an error.** Every lookup returns
`found: false` rather than raising, so an automation can branch on it
without a `try`/`except`. Genuine failures still raise.

### `hospitable.send_message`

Submits a message to a reservation's guest thread. This is the only
service that writes.

**It returns acceptance, not delivery confirmation.** Hospitable
answers with HTTP 202, which means the message was *accepted for
asynchronous delivery*. It confirms that Hospitable took
responsibility for the message, and nothing beyond that: not that the
guest's channel received it, and not that the guest read it. The
integration has no way to observe either, so it never claims them.

| Field | Required | Notes |
| --- | --- | --- |
| `body` | Yes | The message text. Transmitted exactly as written. |
| `entity_id` | One of | A Hospitable entity identifying the reservation. |
| `reservation_uuid` | One of | The reservation UUID. Give this or `entity_id`, not both. |
| `images` | No | Up to three image URLs. |
| `sender_id` | No | Co-host `user_id` to send on behalf of. **Airbnb only** — supplying it for any other platform is rejected before any request is made. Discover the value with `get_property_info`. |
| `config_entry_id` | No | Account to use. |

### `hospitable.get_messages`

Returns the message thread for a reservation. Takes `entity_id` or
`reservation_uuid`, plus optional `config_entry_id`.

The Hospitable messages endpoint silently ignores `page` and `per_page`,
so the whole thread comes back in one response. Message bodies are
returned to the caller but are never logged and never stored as entity
attributes.

### `hospitable.get_scheduled_messages`

Looks up pending future automated messages on demand. The action is
read-only: it does not poll, keep history, or send or change messages.
It returns schedule metadata by default.

Provide exactly one target in `data`: a `reservation_uuid` (not a booking
confirmation code), or an `entity_id` for a Hospitable reservation-status
sensor that currently reports a reservation and belongs to the selected
account. If multiple Hospitable accounts are loaded, also provide
`config_entry_id`; with one loaded account you can omit it.

Use `response_variable` to capture the response in an automation. For example,
this action sequence uses a synthetic UUID and exposes the earliest send time
as `next_send_time` for later steps:

```yaml
actions:
  - action: hospitable.get_scheduled_messages
    data:
      reservation_uuid: "11111111-2222-3333-4444-555555555555"
      # Instead of reservation_uuid, use entity_id:
      # entity_id: sensor.example_property_reservation_status
      # Uncomment and replace if multiple accounts are loaded:
      # config_entry_id: "01JX0000000000000000000000"
    response_variable: scheduled
  - variables:
      next_send_time: >-
        {{ scheduled.messages[0].scheduled_send_time
           if scheduled.found and scheduled.messages else none }}
```

The result contains `reservation_uuid`, `found`, and `messages`. Each
message contains only `id` and `scheduled_send_time` (ISO 8601 with a UTC
offset) by default, ordered by send time, earliest first. Set
`include_message: true` to add the exact resolved `message` text, or `null`
if it is absent. Invalid message data on a pending future row fails the
opted-in lookup rather than returning partial results. Home Assistant
automation traces may retain opted-in text; do not share those traces.

- `found: true` with `messages: []` means there are no pending future messages.
- `found: false` with `messages: []` means the lookup returned not found
  for the selected account. The action does not check other accounts.
- Other failures raise a Home Assistant action error and return no response,
  rather than an empty schedule. Follow the error guidance for reauthentication
  or when to retry a throttled lookup.

### `hospitable.edit_scheduled_message`

Change only the text of one existing scheduled message. Use its
`scheduled_message_id` from the lookup, your replacement `message`, and the
same `config_entry_id` if you have multiple accounts. The scheduled time
does not change. This action neither sends immediately nor returns data.

This synthetic sequence edits the earliest pending message, if there is one.
For a real automation, make sure the selected ID is the message you intend to
change. Replace the example account ID in both steps; if only one Hospitable
account is loaded, you can omit it from both.

```yaml
actions:
  - action: hospitable.get_scheduled_messages
    data:
      reservation_uuid: "11111111-2222-3333-4444-555555555555"
      config_entry_id: "01JX0000000000000000000000"
    response_variable: scheduled
  - condition: template
    value_template: "{{ scheduled.found and scheduled.messages | count > 0 }}"
  - action: hospitable.edit_scheduled_message
    data:
      scheduled_message_id: "{{ scheduled.messages[0].id }}"
      message: "Please check the welcome guide for parking instructions."
      config_entry_id: "01JX0000000000000000000000"
```

### `hospitable.reschedule_scheduled_message`

Change only the send time of a pending scheduled message. Use the
`reservation_uuid` and `scheduled_message_id` from the same lookup, the same
`config_entry_id` if you have multiple accounts, and a future `new_send_time`
in reservation-local `YYYY-MM-DD HH:mm`. This action does not send immediately
or return data, and it leaves the message text unchanged.

Use the reservation's local time, not Home Assistant's time zone or the UTC
offset shown for the old send time. Choose a minute that is neither skipped
nor repeated during a daylight saving or other time-zone transition. The
action will not update a message if the reservation's zone cannot be verified.
In particular, a literal `UTC` in the provider's schedule may be a fallback, so
it isn't sufficient to verify the zone.

```yaml
actions:
  - action: hospitable.get_scheduled_messages
    data:
      reservation_uuid: "11111111-2222-3333-4444-555555555555"
      config_entry_id: "01JX0000000000000000000000"
    response_variable: scheduled
  - condition: template
    value_template: "{{ scheduled.found and scheduled.messages | count > 0 }}"
  - action: hospitable.reschedule_scheduled_message
    data:
      reservation_uuid: "{{ scheduled.reservation_uuid }}"
      scheduled_message_id: "{{ scheduled.messages[0].id }}"
      new_send_time: "2030-07-01 10:00"
      config_entry_id: "01JX0000000000000000000000"
```

The update actions do not accept `response_variable`; use it only for the
lookup. If Hospitable does not confirm an update, it may still have applied.
Check the message in Hospitable before deciding whether to try again. The
integration does not retry either update automatically.

### `hospitable.replace_scheduled_message_placeholders`

Fill literal markers in the resolved text of a pending message. Provide the
reservation UUID, not its confirmation code or a sensor. If more than one
Hospitable account is loaded, select one with `config_entry_id`. An edit
checks only that reservation under that account and never falls back to
another account.

To choose a specific message, use its exact `scheduled_message_id` from
the same reservation and account's lookup. The metadata-only lookup is
enough; `include_message` is not needed for an edit. An invalid ID never
selects another message.

```yaml
action: hospitable.replace_scheduled_message_placeholders
data:
  reservation_uuid: "11111111-2222-4333-8444-555555555555"
  scheduled_message_id: "mock-scheduled-message"
  replacements: ["<ITEM>", "000_SAMPLE"]
```

To choose by markers, omit `scheduled_message_id`. All pending future
messages must have readable text and exactly one must contain every marker.
If none match, check the reservation and markers. If more than one matches,
use a fresh lookup ID or unique markers. If any pending text is unreadable,
check the relevant message in Hospitable.

```yaml
action: hospitable.replace_scheduled_message_placeholders
data:
  reservation_uuid: "11111111-2222-4333-8444-555555555555"
  replacements:
    - ["<ITEM>", "000_SAMPLE"]
    - ["<EXTRA>", ""]
```

Use a native `[marker, value]` pair or a nonempty list of pairs, not a
string containing YAML. Quote numeric-looking text and use `""` for
deletion. Markers are case-sensitive; the action replaces all matching
occurrences in the original text and rejects overlapping matches or a
blank result.

In a script, pass a native templated `data` mapping to preserve the text
types of IDs and values. The example below edits only if the metadata
lookup returns exactly one message; don't use the first row to choose
among several. With multiple accounts, include the same `config_entry_id`
in both action data mappings.

```yaml
- action: hospitable.get_scheduled_messages
  data:
    reservation_uuid: "11111111-2222-4333-8444-555555555555"
  response_variable: scheduled
- if:
    - condition: template
      value_template: "{{ scheduled.found and scheduled.messages | count == 1 }}"
  then:
    - action: hospitable.replace_scheduled_message_placeholders
      data: >-
        {{ {
          "reservation_uuid": scheduled.reservation_uuid,
          "scheduled_message_id": scheduled.messages[0].id,
          "replacements": [["<ITEM>", "000_SAMPLE"]]
        } }}
```

This action does not send immediately, change the scheduled time, or
return response data. If Hospitable does not confirm the edit, it may
still have applied. Check the message in Hospitable before editing again.
The integration does not retry or read back the message on its own.
Home Assistant automation traces may retain private inputs and opted-in
message text; do not share those traces.

The fresh schedule GET and the text-only PATCH are **not atomic**.
A concurrent edit can be overwritten even if Hospitable confirms the
update. The public API does not document whether the edited message
will continue to follow reservation or messaging-rule changes.

### `hospitable.find_reservation`

Returns one reservation's detail. Takes `entity_id` or
`reservation_uuid`, plus optional `config_entry_id`.

### `hospitable.get_reservations`

Returns the reservations for one property. Requires a `property_id`
or an entity/device target identifying the property, because
Hospitable rejects a reservations request without a property filter
(see [spec 001 OQ-004](#known-upstream-limitation-spec-001-oq-004)).

| Field | Required | Notes |
| --- | --- | --- |
| `property_id` | One of | The property UUID. Give this or target the entity/device. |
| `entity_id` | One of | A Hospitable entity identifying the property. |
| `device_id` | One of | A Hospitable device identifying the property. |
| `lookforward_days` | No | Days ahead from today. Range 1–1095 (roughly three years). When omitted, inherits the configured `lookahead_days` option. Hospitable rejects queries more than three years ahead with an HTTP 400 whose message misleadingly cites prices and availabilities. |
| `lookbackward_days` | No | Days behind from today. Range 0–365. Fixed default of 7 when omitted; does **not** inherit from the `lookback_days` option. |
| `config_entry_id` | No | Account to use. |

The asymmetry between forward and backward defaults is deliberate:
the action is an interactive lookup tool, whereas the sensors are
ongoing monitoring, so inheriting the full sensor lookback window
would pull more history than an ad-hoc query typically needs.

### `hospitable.get_property_info`

Returns one property's raw detail including `listings` and their
`co_hosts`. Requires a `property_id` or an entity/device target.
Use `list_properties` to discover available property IDs.

Co-host entries may include that co-host's own contact details
(`email`, `phone_numbers`). Those are third-party details belonging
to your team rather than to a guest, but the `guest_contact_details`
option **does** govern them: with the opt-in off, co-host contact
fields are dropped; with it on, they are returned. The same gating
applies to listing-level contact fields (`platform_email`,
`platform_picture`).

### `hospitable.list_properties`

Returns every known property for the account with curated metadata
including listing co-host identifiers. Served entirely from the
coordinator cache — no additional API request is made. Use this to
discover the `property_id` values that `get_reservations` and
`get_property_info` require.

### Worked example

```yaml
automation:
  - alias: Greet the guest once they have checked in
    triggers:
      - trigger: state
        entity_id: sensor.example_beach_house_reservation_status
        to: occupied
    actions:
      # send_message accepts the entity directly, so no lookup is
      # needed just to address the message. find_reservation is used
      # here only to confirm there really is a reservation to answer,
      # and to show that not-found is a value rather than an error.
      - action: hospitable.find_reservation
        data:
          entity_id: sensor.example_beach_house_reservation_status
        response_variable: reservation
      - condition: template
        value_template: "{{ reservation.found }}"
      - action: hospitable.send_message
        data:
          entity_id: sensor.example_beach_house_reservation_status
          body: >-
            Welcome! The wifi password is on the fridge. Message us here
            if you need anything.
        response_variable: outcome
      # outcome.accepted is TRUE when Hospitable accepted the message
      # for delivery. It does NOT mean the guest has received it.
      - action: persistent_notification.create
        data:
          message: "Welcome message accepted: {{ outcome.accepted }}"
```

## Rate limits

Two limits apply. **They have different evidence tiers and must not be
treated as equally certain.**

| Limit | Scope | Applies to | Evidence tier |
| --- | --- | --- | --- |
| 2 requests per 60 seconds | Per **reservation** | Reading a message thread; documented as also applying to sending | **CONFIRMED-BY-TEST** |
| 50 requests per 5 minutes | Per **token** | Message operations | **DOCUMENTED-ONLY** |

The per-reservation limit was confirmed by a read-only probe on
2026-08-12: exhausting one reservation into an HTTP 429 and immediately
requesting a different reservation returned HTTP 200 with a fresh
allowance, which proves the bucket is per reservation and not global.
The messages endpoint returns the `x-ratelimit-limit` and
`x-ratelimit-remaining` headers, and on a 429 also `retry-after` and
`x-ratelimit-reset`.

The per-token 50-per-5-minutes limit is taken from Hospitable's
documentation and **has never been observed**. The integration enforces
it locally anyway, because enforcing a limit that may not exist costs
nothing and exceeding one that does is worse. What is tested is the
enforcement; the upstream existence of this limit is not.

`/properties`, `/reservations` and `/tasks` expose **no** rate-limit
headers at all. The limits above should not be generalised to them.

The budget is shared per **token**, not per config entry. Two config
entries using the same Personal Access Token draw on one budget.

### Enabling awaiting-host-reply consumes budget

The `awaiting_host_reply` option reads message threads, so it consumes
per-reservation budget. The message poll is therefore held to at most
one fetch per 60 seconds per reservation, which deliberately leaves
half the confirmed allowance free for messages you send yourself.

That floor is a **conservative choice, not a measured upstream
maximum**, and the reason is [spec 002 OQ-007](#open-questions): it is not known
whether reads and writes draw on the same per-reservation bucket. If
they do, an aggressive poll could consume budget you need to send a
message. The integration is defensive in both directions rather than
assuming an answer.

If a poll is refused or throttled, the message entities keep their last
known values and the poll does not fail. A 429 carrying `retry-after`
is honoured; one without it backs off on a local schedule.

## Evidence tiers

This documentation distinguishes three tiers, and they are not
interchangeable:

- **CONFIRMED-BY-TEST** — observed against the live API by a read-only
  probe, or enforced by an automated test in this repository.
- **DOCUMENTED-ONLY** — stated by Hospitable's documentation and never
  observed here.
- **INFERRED** — deduced from behaviour and neither documented nor
  directly observed.

## Open questions

Two questions remain genuinely open and cannot be closed without
further end-to-end testing against the live API.

- **spec 002 OQ-001 — the shape of the 202 response body.** The
  integration handles a correlation identifier if one is present and
  treats an empty body as success rather than as an error, because it
  does not know which it will get. A single successful send confirmed
  acceptance but did not reveal the body's structure.
- **spec 002 OQ-007 — whether reads and writes share one
  per-reservation bucket.** The confirmed read limit and the
  documented send limit are both 2 per 60 seconds per reservation,
  which makes a shared bucket plausible but unproven. A single send
  reveals nothing about bucket sharing.

**spec 002 OQ-005 is closed** (CONFIRMED, 2026-08-13/14): a Personal
Access Token created with read and write permissions sends a message
successfully. This was confirmed by the maintainer's manual end-to-end
validation against his own account — not by an automated probe or a
repository test. HTTP 202 still means *accepted for asynchronous
delivery*; whether the guest's channel received or displayed it is
unobserved.

**spec 002 OQ-002 is closed** (CONFIRMED-BY-TEST, 2026-08-12): the
messages endpoint is not paginated and silently ignores `page` and
`per_page`. `/tasks` pagination, by contrast, is real.

## Diagnostics

Downloading diagnostics from the integration's entry gives configuration
and coordinator state with guest fields shown as `**REDACTED**`. Each
coordinator section includes a `last_trace_id` for correlating with
upstream support; a trace identifier is treated as operational data,
not personal data. The Personal Access Token is never included;
`token_expires` gives only its expiry date (or `null` if unreadable).

## Terminology

User-facing text calls the rental object a **property**. It must not call
that object a listing or a unit. The `property_info` diagnostic attribute
named `listings` is the code-level API-derived channel reference list;
it is not a user-facing name for the property itself.

## Known upstream limitation: spec 001 OQ-004

Hospitable requires a `properties[]` filter on `GET /reservations`. A
request without that filter returns HTTP 400. Because of that upstream
API design, the integration cannot enumerate reservations for properties
that the user has not selected.

Consequence: if a reservation belongs to a property that is not selected,
it is invisible to this integration. There is no orphan-reservation
discovery path, and this is not a bug the integration can fix locally.

## Release notes

Release notes live in `releasenotes/notes/` as
[reno](https://docs.openstack.org/reno/latest/) snippets, written in
Markdown. Add one in the same pull request as the change it describes:

```bash
uv run reno new <slug>
uv run reno lint
```

Fill in the sections that apply (`upgrade`, `features`, `fixes`,
`deprecations` or `security`) and delete the rest. A breaking change
(a `Type!:` title or the `breaking-change` label) must add a note. The
draft GitHub release shows every note added since the last release tag,
between the downloads badge and the list of pull requests. Until the
first release is published, that list compares against the
repository's first commit, so it covers every merged pull request. To
preview it (reno only sees notes that are committed or staged with
`git add`):

```bash
uv run python scripts/render_release_notes.py
```
