<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Feature Specification: Scheduled Message Lookup

**Feature Branch**: `005-scheduled-message-lookup`

**Created**: 2026-12-26

**Status**: Draft

**Input**: [Issue #217][issue] —
Check what's scheduled to go out for one reservation without reading
sent messages or changing the schedule.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Check a reservation's message schedule (Priority: P1)

A host or Home Assistant automation author wants to see which outbound
messages are still due and when the next one is scheduled, without
opening Hospitable or exposing guest message text.

**Why this priority**: A reliable schedule and stable message IDs let
hosts inspect upcoming communications without touching them.

**Independent Test**: Run the action for a known reservation with two
upcoming messages and at least one ineligible message. Check the
returned IDs and send times against the prepared schedule.

**Acceptance Scenarios**:

1. **Given** a reservation with two pending future messages, one past-due
   message, and a cancelled future message, **when** the host looks up
   the reservation by UUID, **then** only the two pending future
   messages are returned, earliest first, with their IDs and send times.
2. **Given** an existing reservation with no pending future messages,
   **when** the lookup succeeds, **then** the caller gets an empty list
   with `found: true`.
3. **Given** an unknown reservation, **when** Hospitable definitively
   reports it missing, **then** the caller gets an empty list with
   `found: false`. **Given** access is denied, the request times out,
   or the information is incomplete, **then** the lookup fails with an
   actionable Home Assistant error and no response data.
4. **Given** an unchanged schedule, **when** the caller repeats the
   lookup, **then** the same messages have the same IDs. If Hospitable's
   schedule has changed before a later call, that call reflects the
   new schedule.
5. **Given** upstream data contains guest details, resolved message
   text, or unfamiliar fields, **when** the action is called, **then**
   the caller receives only permitted lookup metadata or a safe error.
   Other fields do not appear in errors, logs, diagnostics, or
   Home Assistant entity state, even if guest contact sharing is enabled.
6. **Given** the integration has been left idle or restarted without
   calling this action, **then** it does not fetch scheduled messages.
   Running the action does not send, cancel, or change any message.

### User Story 2 - Look up the schedule in the right account (Priority: P2)

A host with more than one Hospitable account wants to use the same
account selection and reservation targeting as existing Home Assistant
actions without risking a lookup in the wrong account.

**Why this priority**: Each call must stay within the selected account.

**Independent Test**: Configure two accounts and verify that a lookup
uses only the chosen account and rejects a target from the other one.

**Acceptance Scenarios**:

1. **Given** exactly one loaded account, **when** the caller omits the
   account selection, **then** that account is used. **Given** multiple
   loaded accounts, omission instead asks the caller to select one.
2. **Given** a selected loaded account and its Hospitable
   reservation-status sensor reporting a UUID in `reservation_id`,
   **when** the caller targets that sensor instead of entering the
   UUID, **then** the result includes the resolved UUID and is the
   same as a direct UUID lookup.
3. **Given** no usable account, an invalid or conflicting input, or a
   sensor from a different account, **when** the action is called,
   **then** the caller gets a validation error before any lookup.
4. **Given** a valid direct UUID not accessible to the selected
   account, **when** the lookup runs, **then** only that account is
   queried and the outcome follows the not-found or error rules.

### Edge Cases

- Messages scheduled at or before the start of the lookup are not
  upcoming. This cutoff is the same for the entire result. Pending
  messages with identical future send times are all included; their
  relative order is not guaranteed.
- A sent message never qualifies, even if its scheduled time is in
  the future.
- If a complete result cannot be determined, the caller gets an error
  rather than a partial list, even if some messages were readable.
- A confirmation code, two targets, neither target, or an entity
  that does not currently identify a reservation is invalid.
- An automation call without a response variable is rejected before
  lookup, as with existing reservation lookups.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Home Assistant MUST provide an on-demand, read-only action
  named `hospitable.get_scheduled_messages` that looks up one reservation.
  It MUST take exactly one of `reservation_uuid` or `entity_id`. The
  supported entity target is the selected account's Hospitable
  reservation-status sensor, whose `reservation_id` attribute gives
  the UUID. The action MUST reject invalid or conflicting inputs and
  sensor targets from other accounts before lookup. Like
  `hospitable.get_messages`, this action MUST require the caller to
  request response data. Its help MUST explain targeting, the response
  variable for automations, and the result fields.
- **FR-002**: The action MUST use the explicitly selected loaded
  Hospitable account (`config_entry_id`) or the sole loaded account if
  no choice was given. It MUST reject the call when no matching account
  is loaded or the choice is ambiguous. A direct UUID MUST be looked
  up only under the selected account, without attempting to discover
  or fall back to another account.
- **FR-003**: A successful lookup MUST return the complete list of
  pending automated outbound messages with send times after the
  lookup time, sorted earliest first. It MUST exclude sent, cancelled,
  and past-due messages.
- **FR-004**: Each entry in the action's `messages` list MUST contain
  `id` (the stable Hospitable scheduled-message ID as text) and
  `scheduled_send_time` (an ISO 8601 date and time with a UTC offset,
  including `Z` for UTC). The action MUST preserve Hospitable's ID
  across repeated lookups, without deriving it from the time or order.
- **FR-005**: The action response MUST include `reservation_uuid`
  (the target UUID as text, supplied directly or resolved from the
  entity), `found` (true or false), and `messages` (a list).
  A successful lookup MUST return `found: true`, including
  when `messages` is empty. If Hospitable definitively reports the
  reservation missing, the action MUST return `found: false` and an
  empty list. As with existing lookups, unavailable access, failed
  requests, and indeterminate or incomplete results MUST raise an
  actionable Home Assistant action error with no response data.
- **FR-006**: The lookup MUST follow existing action-response privacy
  rules. It MUST return only the lookup outcome, reservation UUID, and
  eligible message IDs and times to the caller. Guest details, message
  bodies, credentials, and raw provider payloads MUST NOT be exposed in
  responses, errors, logs, diagnostics, or entity state.
- **FR-007**: Scheduled-message data MUST be fetched only when the
  action is called, with no background polling, new entities, or stored
  schedule history. The action MUST NOT send or change anything.

### Key Entities *(include if feature involves data)*

- **Hospitable account**: The loaded account within which the lookup
  is authorized.
- **Reservation**: The single booking identified by its UUID.
- **Scheduled message**: An automated outbound message for that
  reservation, identified by a stable scheduled-message ID and a send
  time. The action returns it only if it is pending and upcoming.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In every acceptance case with a known schedule, one call
  returns all and only the eligible IDs with the correct send times in
  earliest-first order.
- **SC-002**: In every empty, not-found, and failed lookup acceptance
  case, the caller can distinguish the three outcomes without consulting
  logs or Hospitable.
- **SC-003**: At least four of five Home Assistant automation authors
  given a valid reservation UUID can find the next scheduled send time,
  or recognise that nothing is scheduled, in under two minutes using
  the action's help.
- **SC-004**: No guest details or message bodies are exposed in the
  privacy cases, and no scheduled-message fetch occurs without a call.

## Assumptions

- The action uses the integration's existing personal access token setup;
  users are not expected to configure another credential.
- Confirmation-code input, multi-reservation lookup, sent-message
  history, rescheduling and editing (#218 and #219), sending,
  cancelling, and restoring messages are out of scope.

### Evidence and planning gate

- **Owner-reported documentation**: The [issue comment][discovery]
  identifies `GET /v2/reservations/{identifier}/scheduled-messages`
  with `pat:read`, a permission already covered by integration setup.
  This is not a live access check for this endpoint.
- **MCP metadata only**: The tool accepts a UUID or confirmation code,
  describes automated messages ordered by send time, and documents
  scheduled-message IDs and resolved text. This is not evidence of
  what the REST response contains or which inputs this action accepts.
- **PLAN must verify before implementation**: Use authoritative
  Hospitable documentation or, if necessary, privacy-safe read-only
  verification to confirm access with the existing token permissions;
  the response shape and the presence and stability of IDs; reliable
  pending-versus-sent and cancelled semantics without assuming a status
  field; send-time format and timezone; pagination or other completeness
  limits; empty versus not-found responses; and whether bodies or guest
  fields are returned and need to be discarded. Do not capture or
  publish credentials, raw payloads, guest identifiers, or message text.
  If the source cannot support the required result, bring that scope
  decision back to the PM rather than guessing or changing the contract.

[issue]: https://github.com/tykeal/homeassistant-hospitable/issues/217
[discovery]: https://github.com/tykeal/homeassistant-hospitable/issues/217#issuecomment-8098545324
