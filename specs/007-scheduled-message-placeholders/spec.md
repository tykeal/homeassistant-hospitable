<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Feature Specification: Scheduled Message Placeholders

**Feature Branch**: `docs/scheduled-message-placeholders`

**Created**: 2026-12-27

**Status**: Draft

**Input**: [Issue #232][issue] — let hosts insert an automation-supplied door
code into an existing scheduled message without rewriting the rest of it,
changing its send time, or sending it early. Let callers inspect the resolved
body only when they explicitly ask for it.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Fill markers in a chosen scheduled message (Priority: P1)

A host's Home Assistant automation uses the message ID from an earlier
schedule lookup and supplies a door code as text. The action confirms that
the same message is still pending for the right reservation before changing it.

**Why this priority**: An explicit choice lets a host safely personalize one
message even if the same placeholder appears in other scheduled messages.

**Independent Test**: Use a synthetic schedule with two eligible messages
containing the same marker and an ID from the metadata-only lookup. Replace
the marker in the selected message and compare both messages and send times.

**Acceptance Scenarios**:

1. **Given** two pending future messages in one reservation with the same
   marker, **when** the caller supplies one message's lookup ID and a single
   `[marker, value]` pair whose value is text with leading zeroes, **then**
   only that message is updated, the value retains its leading zeroes, and
   the send time and the other message are unchanged. The action does not
   send anything immediately or return any response data.
2. **Given** a supplied ID is missing from the current schedule, belongs to
   a different reservation or account, is no longer eligible, or the chosen
   body cannot be read or lacks a requested marker, **when** the action is
   called, **then** it tells the caller what to check and submits no update,
   even if another eligible message contains all the markers.
3. **Given** the selected body repeats a marker and the caller supplies
   several different pairs, one of whose values contains another marker,
   **when** the action runs, **then** all non-overlapping occurrences in the
   original are replaced, text outside those occurrences is unchanged, and
   the marker inside the newly inserted value is left literal.
4. **Given** a supplied ID is blank, null, or not text, or the replacement
   input contains duplicate markers or invalid pairs, **when** the action
   is called, **then** it rejects the input before contacting Hospitable.
5. **Given** a complete schedule with one eligible row for the supplied
   ID and an unreadable body on a different eligible row, **when** the
   chosen row contains all markers, **then** only the chosen message is
   updated. The other body is not needed for explicit-ID selection.

---

### User Story 2 - Find the intended message by its markers (Priority: P2)

A host can omit the ID when the requested markers can identify just one
pending message in a reservation. The automation stops rather than guessing
if the schedule does not prove which message to edit.

**Why this priority**: A host can use a distinctive set of markers without
first fetching and storing a message ID or body in the automation.

**Independent Test**: Use only the replacement action on a prepared schedule.
Vary the eligible bodies so zero, one, or two contain the full marker set.

**Acceptance Scenarios**:

1. **Given** two or more eligible messages and only one contains all the
   requested markers, **when** the caller omits the ID and provides those
   pairs, **then** only the full match is updated, once. Messages with a
   subset of the markers, or messages already sent, cancelled, failed, or
   due, cannot be selected.
2. **Given** no eligible message contains all markers or more than one
   eligible message contains all of them, **when** the caller omits the ID,
   **then** no update is submitted. A no-match error advises checking the
   reservation and markers; a multiple-match error advises specifying a
   fresh lookup ID or making the markers unique to one message.
3. **Given** one visible body matches but another eligible body cannot be
   read, or the selected body contains overlapping occurrences, **when**
   the action runs without an ID, **then** it fails safely without a
   partial edit or update. A missing body on an ineligible message does
   not block a match.
4. **Given** the same marker set occurs in two loaded accounts, **when**
   the caller selects one account, **then** only that account is consulted.
   With multiple loaded accounts and no selection, no lookup or update is
   attempted. With exactly one loaded account, omission uses that account.

---

### User Story 3 - Inspect the resolved body on demand (Priority: P3)

A host debugging an automation can ask to see the message as currently
resolved by Hospitable, without enabling body access for existing callers.

**Why this priority**: The host can check whether a marker is present without
making guest text visible in routine schedule lookups.

**Independent Test**: Compare metadata-only and opted-in lookups against the
same synthetic schedule, including an eligible message with no body.

**Acceptance Scenarios**:

1. **Given** a schedule with text and extra provider details, **when** the
   caller omits `include_message` or sets it to `false`, **then** the usual
   result is unchanged and no body field is present.
2. **Given** that same schedule includes an eligible message with a resolved
   body and one whose body is absent or null, **when** the caller sets
   `include_message` to `true`, **then** the eligible list is unchanged and
   each item adds only `message`: the exact resolved body or `null`.
3. **Given** a `found: false` result, an empty schedule, or a failed lookup,
   **when** the caller opts in, **then** the existing distinction between
   not found, empty, and failure still applies. No message can be edited or
   sent through this option.
4. **Given** the caller reads the action help, **when** they choose whether
   to request a body or pass a sensitive replacement, **then** the help
   explains that Home Assistant traces can retain caller inputs or the
   opted-in body and should not be shared with that content.
5. **Given** an otherwise eligible item has a body that is neither text
   nor null, **when** the caller opts in, **then** the lookup fails with a
   safe error and no partial result. Without opt-in, the lookup still
   returns the same metadata as before.

### Shared Failure and Privacy Acceptance Scenarios

1. **Given** an incomplete schedule with one visible explicit-ID match, a
   marker match whose ID is duplicated even by an ineligible row, or a
   selected message that becomes due before submission, **when** the
   replacement action checks the target, **then** it submits no update.
2. **Given** a failed schedule check, a definite write rejection, or a
   lost or contradictory write confirmation, **when** the action fails,
   **then** the caller can distinguish those outcomes without reading
   logs. The first attempts no write; the others attempt only one write,
   with no retry or follow-up lookup. A confirmation that echoes the
   expected body and time but shows the message sent, cancelled, failed,
   or no longer future is indeterminate, not a success.
3. **Given** the provider throttles the schedule read or update, or a
   cooldown starts after a successful read but before the update,
   **when** the caller tries to finish or makes a later call during the
   wait, **then** the selected account gets safe wait guidance and no
   new requests during cooldown. Another loaded account is unaffected.
   With rejected credentials, only the selected account is asked to
   reauthenticate; an access or capability denial never asks for that.
4. **Given** synthetic sensitive text in action inputs, an unsupported
   field name, provider bodies, and nested errors, **when** either action
   runs, **then** none of that text appears in integration logs, errors
   or their causes, state, diagnostics, or replacement results. Only the
   explicitly opted-in lookup returns the eligible resolved body, and
   it exposes no other provider fields beyond the existing metadata.

### Edge Cases

- **Invalid targets and input**: An unusable account, invalid reservation
  UUID, empty pair list, wrong pair length, non-text value, empty or
  all-whitespace marker, unsupported field, or non-boolean lookup flag
  causes a safe validation error before remote work. A call after the last
  account unloads reaches no account.
- **Literal matching**: Case differences do not match. Text that looks
  like a pattern is treated literally. Distinct, adjacent matches are
  allowed; intersecting occurrences are rejected, including overlaps of
  a marker with itself. If empty replacement values would leave an empty
  or all-whitespace body, nothing is submitted.
- **Incomplete information or stale schedule**: If current evidence cannot
  establish identity, scope, eligibility, or a readable target body, no
  update is submitted. A message that becomes due before submission is
  ineligible. The read is not a lock; another change after it can affect
  what Hospitable accepts or confirms. Do not assume a generic rejection
  proves that a message has already been sent.
- **Provider errors**: Credential rejection starts reauthentication only
  for the selected account; access or capability denial does not. A
  throttled account receives safe wait guidance and no requests during its
  cooldown. Other accounts are unaffected; the action never retries.
- **Unconfirmed update**: A failed read means nothing was submitted. If
  contact is lost after a change may have been submitted, or Hospitable
  does not clearly confirm the exact message, body, and original send
  instant, tell the caller to check the message before trying again.
- **Private content and idle operation**: Neither raw provider errors nor
  validation failures expose supplied text or resolved content in
  integration-generated output. Startup, reload, and idle time do not
  fetch or change scheduled messages.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `hospitable.get_scheduled_messages` MUST accept the optional
  boolean `include_message`, defaulting to `false`. Omitted and `false`
  MUST retain the response schema from [spec 005][lookup-spec]: the same
  `reservation_uuid`, `found`, and `messages` with only `id` and
  `scheduled_send_time` per eligible item. Targeting, response handling,
  ordering, eligibility, and empty, not-found, and error results MUST NOT
  otherwise change.
- **FR-002**: With `include_message: true`, each eligible item MUST add
  only `message`: the exact resolved body supplied by Hospitable, or
  `null` if absent or null there. The action MUST NOT substitute a
  template, another source, or other provider fields. Malformed body data
  on an eligible item is a safe lookup error when opted in; the opt-in
  MUST NOT introduce new body-related failures for existing callers.
- **FR-003**: `hospitable.replace_scheduled_message_placeholders` MUST
  accept `reservation_uuid`, the existing optional `config_entry_id`,
  optional `scheduled_message_id`, and required `replacements`. Success
  MUST complete without response data; failure MUST raise an actionable,
  sanitized Home Assistant action error.
- **FR-004**: The replacement action MUST accept `replacements` as one
  `[marker, value]` pair or a nonempty list of such pairs. Markers MUST be
  nonblank text; values MUST be text, including an empty string for
  deletion. Valid text MUST be preserved as supplied, with no trimming
  or coercion, so leading zeroes in a string remain intact. Reject
  duplicate markers, invalid input shapes or types, missing required
  inputs, and unsupported fields before remote work. A supplied ID MUST
  be nonblank opaque text preserved exactly; only omission selects
  marker-based targeting.
- **FR-005**: Both actions MUST use the explicitly selected loaded
  Hospitable account or the sole loaded account if no choice was given.
  Reject unusable or ambiguous account selections before remote work.
  Neither action MAY discover or fall back to another account. Both MUST
  follow the existing loaded-account lifecycle and become unavailable
  when the last account unloads.
- **FR-006**: For both targeting modes the replacement action MUST perform
  one fresh, read-only schedule check limited to the supplied reservation
  and selected account. An incomplete schedule or invalid schedule
  metadata MUST prevent submission. The chosen ID MUST occur exactly
  once in the complete schedule, including ineligible rows. The target
  MUST be pending, not sent, cancelled, or failed, and strictly in the
  future at selection and at submission. A supplied ID limits selection
  to that row; its resolved body MUST be readable and contain all markers.
  Unrelated unreadable bodies do not block explicit-ID selection. A stale
  or invalid explicit target MUST NOT fall back to a marker search.
- **FR-007**: With no ID, the action MUST require exactly one pending
  future message whose original resolved body contains all markers. If
  any eligible body is unreadable, uniqueness is not established. Reject
  absent, multiple, or unprovable matches without writing. Do not choose
  by send time, order, or partial matches.
- **FR-008**: The action MUST replace every literal, case-sensitive
  occurrence of each marker in the chosen original body. Match all
  occurrences against the original, not against inserted values. Reject
  overlapping occurrences (including self-overlap), regardless of pair
  order. Preserve all text outside matched spans. The action MUST submit
  no update if any requested replacement cannot be safely applied or if
  the complete resulting body is blank.
- **FR-009**: An admitted replacement MUST attempt at most one text-only
  update to the selected message, preserving its send instant and leaving
  all other messages and templates unchanged. Neither action MAY send
  immediately, send a new message, reschedule, cancel, restore, or
  recreate a message. Neither MAY make automatic retries or follow-up
  checks, run in the background, or store message history.
- **FR-010**: Follow the safe account-scoped error and cooldown behavior
  from [spec 005][lookup-spec] and [spec 006][update-spec]. Credential
  rejection MUST start reauthentication only for the selected account
  without replay; access and capability denials MUST NOT. Throttling on
  either leg MUST respect usable provider wait guidance, block requests
  during the selected account's cooldown, and provide safe next steps.
  If that cooldown begins after the schedule read, do not submit an update.
- **FR-011**: Report replacement success only when the provider reply
  satisfies [spec 006's confirmation rules][update-confirmation], confirms
  the exact ID and expected resolved body, and shows a still-pending
  message with the original, still-future send instant. Different
  timestamp spellings for the same instant do not by themselves make a
  mismatch. A pre-submission failure MUST state that nothing was
  submitted. Distinguish a definite rejection from an indeterminate
  outcome (a write may have taken effect but cannot be confirmed,
  including when the confirmation is invalid or contradictory). For an
  indeterminate outcome, tell the caller to check the message before
  attempting another edit; do not claim that nothing changed.
- **FR-012**: Neither action MAY expose message bodies, markers, values,
  credentials, guest data, or raw provider details in integration logs
  at any level, errors (including underlying errors shown to the caller),
  entity state, or diagnostics. Errors MUST NOT echo raw inputs, even
  names of unsupported fields. The only caller-visible body is the
  opted-in lookup field. The replacement action MUST NOT return or
  persist either original or resulting text. Only the final body may
  be submitted to Hospitable for the intended edit.
- **FR-013**: Action help MUST explain how to use a lookup ID without
  opting in to read the body, how to scope the replacement to a
  reservation and account, how to pass the pair forms and preserve
  leading zeroes with text, and how to handle no match, ambiguity, and an
  unconfirmed outcome. Help MUST state that replacement does not send
  the message, that lookup text is opt-in, and that Home Assistant traces
  may retain caller inputs and opted-in text despite integration privacy
  safeguards.

### Key Entities *(include if feature involves data)*

- **Hospitable account**: The loaded account authorizing the lookup or
  replacement; it is the only account consulted by that call.
- **Reservation**: One booking identified by its UUID; its schedule is
  the complete scope within which to verify or locate a target.
- **Scheduled message**: One outbound message with an opaque lookup ID,
  scheduled send instant, delivery state, and a resolved body that may
  be unavailable.
- **Replacement pair**: A caller-supplied literal marker and its literal
  replacement text. Values may be sensitive; the action obtains no door
  code or guest information on its own.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In every lookup acceptance case, callers who do not opt in
  see exactly the previous result shape. Opted-in callers see only the
  additional resolved body or null on each eligible item.
- **SC-002**: In all successful replacement cases, exactly one intended
  message is updated, text outside the markers in the body that was read
  and its scheduled send time are preserved, and zero messages are sent
  immediately. All invalid, missing, ambiguous, and overlapping cases
  submit zero updates.
- **SC-003**: At least four of five Home Assistant automation authors
  given a prepared schedule and the action help can perform a correct
  single-message replacement on the first attempt within two minutes,
  and can explain what to do if the caller cannot confirm the result.
- **SC-004**: In every privacy and failure acceptance case, no sensitive
  content appears in integration logs, errors, state, diagnostics, or
  replacement results, and every indeterminate case explains how to
  verify the result without an automatic retry.

## Assumptions

- Existing lookup targeting is unchanged, including reservation-status
  sensors. Replacement accepts the lookup's reservation UUID, not a
  confirmation code or a sensor. Neither action adds account credentials
  or crosses account boundaries.
- The replacement action edits one existing resolved scheduled message.
  Generating, retrieving, managing, or rotating door codes, modifying
  templates, searching sent-message history, and changing existing edit
  or reschedule actions are out of scope.
- Home Assistant trace behavior is outside the integration's control.
  Validation uses synthetic schedules and simulated provider responses
  only, without actual codes, guests, or live Hospitable calls.

### Evidence for planning

- The public Hospitable documentation cited in [spec 005 research][lookup-research]
  documents the reservation-scoped schedule, its optional resolved text,
  and the identity and eligibility fields. [Spec 006 research][update-research]
  documents the text-only update and preservation of omitted fields, and the
  limits of confirmation. The published documentation is the authority;
  these claims are not live observations.
- Treat the schedule check as evidence, not a lock. A successful
  confirmation does not establish that a concurrent edit between the
  read and write was preserved. PLAN must assess whether the published
  contract can guard against a stale write within the approved scope.
  If it cannot, bring the remaining overwrite risk to the PM before
  implementation. Also bring back any scope or safe-confirmation gap;
  do not probe or add extra writes or retries.

[issue]: https://github.com/tykeal/homeassistant-hospitable/issues/232
[lookup-spec]: ../005-scheduled-message-lookup/spec.md
[lookup-research]: ../005-scheduled-message-lookup/research.md
[update-spec]: ../006-scheduled-message-updates/spec.md
[update-research]: ../006-scheduled-message-updates/research.md
[update-confirmation]: ../006-scheduled-message-updates/contracts/scheduled-message-updates.md#confirmation
