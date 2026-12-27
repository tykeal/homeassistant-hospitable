<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Data Model: Scheduled Message Placeholders

## Call-local entities

| Entity | Fields and relationships | Validation and lifetime |
| --- | --- | --- |
| Loaded account | One config entry and the exact runtime for this load. Owns its read client, token provider and schedule-update cooldown. | Use only the supplied loaded account, or the sole loaded account on omission. No account discovery. Update binding cannot survive unload/reload. |
| Reservation scope | Strict reservation UUID and selected account. | Lookup also accepts the existing reservation-status sensor route, resolved to a UUID within the selected entry. Replacement takes only the UUID. |
| Schedule snapshot | Ordered sequence of typed rows scoped to that reservation and account. | One HTTP 200 object with a complete `data` array. All rows must have valid metadata, including ineligible rows. Do not consult continuation URLs. Never cache the snapshot. |
| Row metadata | Opaque `id`, offset-bearing `scheduled_for`, usable IANA `timezone`, boolean `failed`, optional/null `sent_at` and `cancelled_at`. | Replacement requires nonblank UTF-8 IDs, preserved as supplied. Index or count the chosen ID over **all** rows. Preserve lookup's existing metadata acceptance and output. |
| Resolved body | Body-aware row extension: exact text, absent/null or invalid type. No unrelated provider fields. | Default decode never reads `message`. A missing or malformed candidate body is unreadable for replacement; whitespace or empty text is readable but cannot contain a nonblank marker. Invalid type is not equivalent to null for opted-in lookup. |
| Replacement pair | Literal nonblank text marker, literal text value (possibly empty). | Normalize either accepted native list shape into one ordered sequence. Reject duplicate markers by exact equality; do not trim, coerce, normalize or log input. |
| Prepared replacement | Selected ID, original exact send instant, final nonblank body and bound-entry evidence. | Call-local; keep content out of representations. Send ID in the path, only final text in JSON, and keep the original instant private for admission/confirmation. |
| Confirmation | Typed pending metadata and exact body echo from HTTP 200. | Require exact ID and text, original send instant by UTC equivalence and still future after parsing. Discard entirely after classification. |
| Cooldown | Monotonic deadline and fallback streak. | Share one update cooldown per loaded entry for replacement GET/PATCH and spec 006 updates. Standalone lookup keeps its independent per-entry read cooldown across both body modes, checked before and after awaited authentication. Persist neither deadline nor message data across reload. |

## Validation and transitions

1. **Validate → bind**: Check exact keys, target and types before
   HTTP. Scope to the selected entry. Failure terminates before
   submission and contains no raw validation input.
2. **Read → prove completeness**: Reject transport failures, non-200
   status, non-object envelopes, non-array `data`, bad metadata, partial
   status or range, next links, truncation, or inconsistent recognized
   pagination flags/counters. Never page. A replacement scoped 404
   fails preflight; a lookup scoped 404 preserves `found: false`.
3. **Select → prepare**: At a fresh selection cutoff, a candidate is
   pending if not failed, sent or cancelled and strictly future. An
   explicit ID must appear once in the full schedule and only its
   eligible body is used. With no ID, every eligible body must be
   readable, exactly one must contain all markers, and its ID must
   appear once in the full schedule. Do not use sorting to choose.
   Determine original literal spans, reject overlap or a blank output,
   then prepare the one-field edit.
4. **Admit → submit**: Check deadline before preparing each request.
   After awaited preparation, check pinned entry identity and deadline
   immediately before each dispatch; for PATCH also compare the
   original instant against a fresh UTC clock. An instant equal to now
   is due. Admission failure must prevent dispatch.
5. **Classify → discard**: Definite rejection, confirmed success or
   indeterminate outcome. Confirmation uses a separate fresh UTC
   check after awaited decoding. Compare exact instants, not strings
   or truncated microseconds. No transition from any outcome back to
   read or write. A later invocation starts independently subject to
   the selected account's cooldown.

The default and opted-in lookup use the same spec 005 eligibility
cutoff, sort order and not-found semantics. Only opted-in lookup returns
text, and only for eligible rows. Neither action saves a snapshot,
issues a state update or adds trace data. Home Assistant itself can
retain caller inputs or opted-in responses.
