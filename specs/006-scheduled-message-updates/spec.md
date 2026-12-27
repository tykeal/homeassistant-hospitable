<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Feature Specification: Scheduled Message Updates

**Feature Branch**: `006-scheduled-message-updates`

**Created**: 2026-12-27

**Status**: Draft

**Input**: [#219][edit-issue] and [#218][reschedule-issue] — let hosts correct
the text or timing of one scheduled guest message without changing the
other field or sending it immediately.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Correct scheduled message text (Priority: P1)

A host or automation author uses a message ID from the scheduled-message
lookup to correct an upcoming guest message without changing when it goes out.

**Why this priority**: A host can fix a mistake without disrupting the
reservation's communication schedule or changing the underlying template.

**Independent Test**: With two pending messages in a prepared schedule, edit
one by its ID. Verify the replacement text, the unchanged send time, and
the unchanged second message without using the reschedule action.

**Acceptance Scenarios**:

1. **Given** a pending message and its lookup ID, **when** the caller
   submits nonblank replacement text, **then** only that message's text is
   replaced; the message stays scheduled for the same instant.
2. **Given** a missing or blank ID, missing or blank text, a value of the
   wrong type, or an attempt to supply a send time, **when** the caller
   invokes the action, **then** Home Assistant explains the invalid input
   without asking Hospitable to update anything.
3. **Given** an ID is stale or belongs to another account,
   **when** the selected account cannot find or edit the message, **then**
   the caller is told to check the account and look up the pending schedule
   again. No other account or update method is tried.
4. **Given** the edit is missing a required value, **when** the caller
   opens the action help, **then** they can identify where to get the
   message ID and how to correct just the text without sending it early.

---

### User Story 2 - Change the scheduled send time (Priority: P2)

A host or automation author moves an upcoming message to a different
reservation-local time without altering the message the guest will receive.

**Why this priority**: The host can accommodate a booking change without
re-entering guest-facing text or relying on Home Assistant's clock setting.

**Independent Test**: Using just the lookup and reschedule actions, move a
prepared message across a daylight-saving offset change while Home Assistant
uses a different time zone. Verify the intended reservation-local send
time, unchanged text, and unchanged neighboring messages.

**Acceptance Scenarios**:

1. **Given** a pending message and its reservation and message IDs from
   lookup, **when** the caller supplies a valid unambiguous future time in
   the reservation's time zone, **then** only the send time changes, even
   if Home Assistant's time zone or the old send-time offset differs.
2. **Given** a malformed date or time, an offset-bearing input, finer than
   minute precision, a repeated or skipped local time, or a time at or
   before the present, **when** the caller tries to reschedule, **then** an
   actionable error is shown and no update is submitted.
3. **Given** the message belongs to a different reservation, is known to
   be non-editable, or its reservation time zone cannot be established
   reliably, **when** the caller tries to reschedule, **then** the caller
   gets a safe explanation and no update is submitted.
4. **Given** the caller also supplies replacement text, **when** the
   reschedule action is invoked, **then** Home Assistant rejects it before
   contacting Hospitable and directs the caller to the separate text action.

### Edge Cases

- **Account selection**: Omitting the account works with one loaded
  account. With more than one, the caller must choose. An invalid or unloaded
  selection, or a call after the last account unloads, reaches no account.
- **Stale lookup**: A message may have been sent, cancelled, become past
  due, or failed since lookup. A known terminal or past-due message is
  non-editable; an earlier lookup is not proof of current editability.
  If Hospitable gives only a generic denial, explain what the caller can
  check rather than attributing a specific state.
- **Authorization and throttling**: If credentials are rejected, only the
  selected account is asked to reauthenticate. An access or capability denial
  does not start reauthentication. If throttled, the caller gets safe
  guidance on when to try again. Calls during cooldown do not contact
  Hospitable; other accounts are unaffected. None of these paths replays
  the update.
- **Unconfirmed update**: If connectivity is lost after a change may
  have been submitted, a remote failure does not say whether the change
  took effect, or the confirmation is missing, malformed, or for the
  wrong message, the caller is told to check the message before trying
  again. An unavailable preflight instead indicates no change was
  submitted.
- **Privacy and idle operation**: If Hospitable echoes guest data on
  success or error, the action does not reproduce it. Startup, idle time,
  and account reload do not trigger reads or writes for these actions.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Home Assistant MUST offer two separate on-demand actions:
  `hospitable.edit_scheduled_message` (#219) and
  `hospitable.reschedule_scheduled_message` (#218). Each acts on one
  existing pending message; neither requires the other. Normal completion
  signals success with no response data; failure raises an actionable
  Home Assistant action error.
- **FR-002**: The edit action MUST accept `scheduled_message_id` (one
  opaque ID from lookup) and `message` (nonblank replacement text).
  It MUST preserve the supplied text as entered and leave the scheduled
  send time untouched; it MUST NOT require or accept a reservation ID
  or a send time.
- **FR-003**: The reschedule action MUST accept `scheduled_message_id`
  (one opaque ID from lookup), `reservation_uuid` (its reservation UUID
  from lookup), and `new_send_time` (the requested reservation-local
  send date and time). It MUST change only the send time and MUST NOT
  require, accept, or re-submit message text.
- **FR-004**: Both actions MUST use the existing loaded-account selection
  (`config_entry_id`) and availability rules. With no selection, they
  MUST use the sole loaded account or reject an ambiguous selection.
  They MUST reject unusable selections before remote work, cease to be
  available when the last account unloads, and never discover or try
  another account.
- **FR-005**: Both actions MUST reject invalid inputs before remote work:
  missing required values, non-text or all-whitespace message IDs or
  replacement text, invalid reservation UUIDs where required, and inputs
  outside the chosen action's accepted fields. They MUST preserve valid
  opaque IDs as supplied, without parsing them as UUIDs or deriving them
  from timestamps.
- **FR-006**: Rescheduling MUST take a reservation-local calendar date
  and clock time in `YYYY-MM-DD HH:mm` form, without an offset or a
  time-zone override. The action MUST use the actual reservation
  time zone's rules for the requested date, not Home Assistant's time
  zone or the old timestamp's offset. It MUST reject malformed inputs
  locally and reject ambiguous, nonexistent, unrepresentable, or not
  strictly future times before submission, without rounding or guessing.
- **FR-007**: Before submitting a reschedule, the action MUST establish
  from current, authoritative information that the exact message is
  pending, belongs to the supplied reservation in the selected account,
  and has a known reservation time zone. If the action cannot establish
  these facts without a read, it MUST make a targeted, read-only
  preflight limited to that reservation and account. If any fact remains
  unverified, the action MUST fail without writing. The existing lookup's
  caller-visible inputs, response fields, and meaning MUST NOT change.
- **FR-008**: Both actions MUST refuse to update a message known to be
  sent, cancelled, failed, or past due. A definite non-editable result MUST
  be explained as such. If Hospitable only reports not found, the error
  MUST say the message was not found in the selected account or is no
  longer available for editing. A definite validation rejection MUST be
  reported as such with advice to check the input and pending schedule,
  without inferring a particular state.
- **FR-009**: An authentication rejection MUST trigger existing reauthentication
  only for the selected account. Denied access or insufficient capability
  MUST produce a distinct error without reauthentication. Throttling MUST
  follow the integration's account-scoped cooldown behavior, respect provider
  wait guidance when usable, and tell the caller when they can try again.
- **FR-010**: A call MUST report success only with a valid confirmation
  for the requested message that is consistent with the requested change.
  If the action cannot determine whether a change that may have been
  submitted took effect, the caller MUST get an indeterminate outcome
  with guidance to check the message before retrying. The action MUST NOT
  claim that no change occurred. Failures before submission MUST indicate
  no update was submitted.
- **FR-011**: Each call MUST attempt at most one update, with no automatic
  replay after any outcome. No action may send immediately, send a new
  message, cancel, restore, recreate, update multiple messages, or edit
  a global message rule. Neither action may run on startup or in the
  background, schedule follow-up checks, poll, or store message history.
- **FR-012**: The feature MUST NOT expose raw message text, guest personal
  data, credentials, or raw provider details in action results, errors,
  integration logs, diagnostics, or entity state. The only message text
  sent to Hospitable by these actions MUST be the replacement explicitly
  supplied by the caller. Failure messages MUST describe the outcome
  and safe next step without echoing action values or provider payloads.
- **FR-013**: Home Assistant action help MUST explain how to use the lookup
  IDs and account selection, which field each action changes, and that
  neither sends immediately. Reschedule help MUST explain the expected
  local date and time, minute precision, and that skipped or repeated
  times must be replaced with an unambiguous future time.

### Key Entities *(include if feature involves data)*

- **Scheduled message**: One outbound message with an opaque lookup ID,
  pending state, text, and scheduled send time.
- **Reservation**: The message's booking, whose UUID scopes a reschedule
  and whose time zone determines the meaning of the requested clock time.
- **Hospitable account**: The loaded account authorizing a call and the
  only account in which the message can be read or updated by that call.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of the successful edit and reschedule acceptance
  cases, exactly the intended message and field change. No case
  dispatches a message immediately or changes a neighboring message.
- **SC-002**: In all invalid-input, known non-editable, account-mismatch,
  and ambiguous-time cases identified before submission, no update is
  attempted. In every rejection or unconfirmed case, callers can tell
  what to do next without reading logs.
- **SC-003**: At least four of five Home Assistant automation authors
  given a prepared lookup result can use the action help to perform
  each change correctly on their first attempt within two minutes per
  action, including choosing the reservation's local time for rescheduling.
- **SC-004**: In all privacy and idle-operation cases, no guest data or
  credentials surface through the integration, and no scheduled-message
  operation occurs without an explicit action call.

## Assumptions

- The existing personal access token setup is sufficient on the
  published contract. Neither action introduces a new credential flow.
- The reschedule caller passes the reservation UUID already returned by
  [spec 005][lookup-spec]. This scopes any preflight without asking the
  caller to know a time-zone identifier or changing the lookup contract.
  The time entered is the wall-clock time the guest's reservation uses.
- Behavior is validated with synthetic schedules and simulated provider
  responses, not real accounts, guests, or messages.

### Evidence and PLAN decisions

- **Confirmed by the published OpenAPI, not a live call**: The
  [operation page][update-reference] and [downloadable operation][update-export]
  document `PATCH /v2/scheduled-messages/{id}` with `pat:write` for PATs.
  The opaque ID is the one returned by the reservation's schedule list.
  Sending only `message` or only `scheduled_for` leaves omitted fields
  unchanged. The documented time is `Y-m-d H:i` in the reservation time
  zone. The optional `send_now` is excluded from both actions. The node
  documents `200` with `{data: ScheduledMessage}`, `400` for validation,
  and `404` for not found.
- **Interpretation, not a provider guarantee**: The operation does not
  publish a distinct status or error-body discriminator for sent,
  cancelled, failed, past-due, or otherwise non-editable messages.
  Treat the provider as the final authority for accepting an update,
  including races after a lookup or preflight. The text action relies on
  that decision for the supplied ID; an earlier lookup is not a lock.
  PLAN must document classification of positive evidence versus generic
  rejection and must not claim the operation makes a preflight atomic.
- **Time-zone source to resolve in PLAN**: Evaluate the
  [reservation schedule operation][list-reference] as a targeted preflight:
  its per-message `timezone` is documented as the reservation's IANA zone.
  Match the exact ID within the specified reservation. The schema allows
  an upstream `UTC` fallback when the reservation/property zone could not
  be resolved; `UTC` alone does not prove the reservation is in UTC. PLAN
  must identify what documented evidence confirms the actual zone,
  including true UTC, and how unresolved, conflicting, or unusable data
  fail closed. Neither the public lookup's timestamp offset nor the
  write response can establish a zone before submission.
- The published contract is the evidence basis. PLAN must bring a
  material UX or scope change back to the PM if the narrow contract
  cannot be supported; a live verification gate is not required.

[edit-issue]: https://github.com/tykeal/homeassistant-hospitable/issues/219
[reschedule-issue]: https://github.com/tykeal/homeassistant-hospitable/issues/218
[lookup-spec]: ../005-scheduled-message-lookup/spec.md
[update-reference]: https://developer.hospitable.com/docs/public-api-docs/00c01c34a4d45-update-scheduled-message
[update-export]: https://stoplight.io/api/v1/projects/hospitable-eng/public-api-docs/nodes/V2/public.json/paths/~1scheduled-messages~1%7Bid%7D/patch?fromExportButton=true&snapshotType=http_operation
[list-reference]: https://developer.hospitable.com/docs/public-api-docs/090ab8363c6ea-list-reservation-scheduled-messages
