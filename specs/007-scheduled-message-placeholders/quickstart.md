<!--
SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
SPDX-License-Identifier: Apache-2.0
-->

# Quickstart: Validate Scheduled Message Placeholders

## Prerequisites and commands

Use a checkout with the implementation under test, Python 3.14 and
`uv`. The current PLAN adds no feature tests or implementation. Run
from the repository root. Use only synthetic, in-memory schedules and
mocked requests (`respx` with the repository pytest settings). Do not
load a real account, use real guest text or call Hospitable live.

```bash
uv sync --locked
uv run pytest tests/api/ -k 'schedule or placeholder'
uv run pytest tests/actions/ -k 'schedule or placeholder'
uv run pytest tests/
uv run ruff check custom_components/ tests/
uv run mypy
pre-commit run --all-files
```

Use the repo Home Assistant fixture and invoke both actions through
`hass.services.async_call`, with blocking calls and response requested
only for lookup. For the composition test, run the
[contract's example script](contracts/scheduled-message-placeholders.md#yaml-input)
with a synthetic fixture, not a live configuration. Record GET/PATCH
counts and inspect the raw mock path and JSON. Freeze and advance UTC
and monotonic time separately, including across awaits.

Scope privacy assertions to integration-controlled output, including
the registry's schema-error debug path that the integration can avoid.
Home Assistant's separate tracing and service-event facilities are not
redacted by the integration; keep synthetic traces local.

For every replacement failure before PATCH dispatch, assert both sanitized
caller-visible guidance that **no update was submitted** and zero PATCH
requests. Apply this to input, account binding, the schedule read, target
selection, literal edit preparation and final admission. For input or
binding failures, also assert zero GETs. Compare with a definite rejection
and an indeterminate confirmation after a dispatched PATCH; neither is an
unsubmitted update.

## Mocked validation scenarios

| Scenario | Expected outcome |
| --- | --- |
| Default, explicit false and true for the same unsorted schedule; mixed text, missing/null body and contextual provider keys | Identical default/false results as before. True adds only text/null on eligible items, same order. Two distinct cases: scoped 404 versus a valid empty 200. |
| Malformed body on an eligible row next to a valid one | Default/false still return metadata; true fails with no partial result. Explicit-ID replacement of the valid row succeeds; marker selection fails safely. Invalid body on a terminal/due row does not block body projection or marker selection. |
| Each YAML pair form plus the script's native templated mapping; pair values with leading zeroes and numeric-looking lookup ID | The registry sees exact strings; success sends one text-only PATCH, returns no data, and sends no message. The script uses the lookup ID without obtaining a body. |
| Explicit target among two matching messages; stale or wrong-account ID; multiple loaded accounts | Only the chosen message changes and keeps its original instant; wrong/stale ID never falls back. Only selected account receives HTTP. No selection with multiple accounts makes no requests. |
| Zero, one, multiple or unprovable marker matches | Only the unique, provable all-marker match writes. Subset and terminal/due rows do not qualify. Verify distinct actionable guidance for no match and ambiguity. |
| Truncation/continuation, malformed metadata in an ineligible row, or otherwise valid chosen ID repeated by an ineligible row | For both targeting modes no PATCH. No next-page request. |
| Repeated original markers, pattern-like strings, adjacent spans, inserted marker text, overlaps across different markers and with itself | Preserve untouched slices and exact case; do not scan inserted values. Reject overlaps independent of pair order. Empty deletion is allowed unless the complete output would be blank. |
| Supplied null/blank/non-text ID, invalid UUID, numeric values, empty/invalid/duplicate pairs, non-boolean lookup flag, arbitrary unknown key carrying a private sentinel | The registered schema raises `ServiceValidationError`, not `probatio.Invalid`. No provider requests, raw names or values in errors or their causes, or raw-data debug record from the registry's schema-error catch. |
| Due at selection, during transformation, after token preparation or while awaiting confirmation decode | Due before dispatch means no PATCH. Due at the post-decode confirmation clock means indeterminate after one PATCH. Equality with now is due. |
| Original instant a positive fraction of a microsecond ahead of a whole-microsecond cutoff | Still future for replacement selection and admission. Crossing that instant during preparation blocks dispatch. Legacy lookup cutoff and formatting stay unchanged. |
| PATCH confirms exact text and equivalent offset timestamp; or changes ID/body/instant, is terminal, loses transport or returns unexpected status | Only exact pending future confirmation succeeds. Include unequal sub-microsecond instants and a same-instant spelling change. Indeterminate advises checking before another edit; never follows up or retries. Definite rejection does not infer terminal state. |
| 401/403/429 on each leg; cooldown starts between GET and PATCH or during token preparation; concurrent completion and deadline boundary | Only selected 401 triggers reauth; no replay. A blocked dispatch is never attempted. Verify valid wait/reset and fallback jitter, no deadline shortening, resume at expiry and independent entry/read-only/update cooldown behavior. |
| Standalone lookup cooldown starts during awaited authentication; 429 with usable reset and no usable `Retry-After` | No lookup dispatch while cooling down, even across changes to `include_message`. Honor reset guidance for that entry; other accounts are unaffected. |
| Setup, reload and idle; unload between requests and final unload | No unsolicited schedule requests. Mid-call unload prevents dispatch on the old runtime. Final unload unregisters both actions. |
| Synthetic sentinels in request fields, provider data, request headers and nested errors, with debug logging enabled | Inspect integration and request-local HTTP logs, exception chains, action results, state and diagnostics. No sentinel leaks except the opted-in eligible body itself. Unrelated HTTP logging still works. |

See [data model](data-model.md) for precise state boundaries and the
[action contract](contracts/scheduled-message-placeholders.md) for
response and error rules.

## Synthetic author check

After green CI, run the same exercise independently with five Home
Assistant automation authors. Use the Developer Tools **Actions** UI
and installed action help for the implementation under test. No live
account or private message text.

1. Before each author, start from a fresh mock session with one loaded
   synthetic account, empty request history and clear cooldowns. Freeze
   UTC at `2030-01-01T12:00:00Z` and reset the mock monotonic clock to
   zero. Mock a complete HTTP 200 schedule (`data` array) at
   `GET /v2/reservations/{uuid}/scheduled-messages` for reservation
   `11111111-2222-4333-8444-555555555555` with these two rows. Both have
   `timezone: UTC`, `failed: false`, `sent_at: null` and
   `cancelled_at: null`.

   | `id` | `scheduled_for` | `message` |
   | --- | --- | --- |
   | `mock-target` | `2030-01-01T13:00:00Z` | `Hello! Item: <ITEM>. Thanks.` |
   | `mock-neighbor` | `2030-01-01T14:00:00Z` | `Reminder: <ITEM>.` |

   Mock `PATCH /v2/scheduled-messages/{id}` for either row with HTTP 200
   and the updated typed row in `data`, preserving its metadata. Record
   requests, simulate updating only the addressed row, and reject unmatched
   requests without network access. Restore the original bodies and send
   times, clear prior inputs and traces, and reset routes, counters and
   clocks between authors.
2. With the UI ready but no prefilled call, hand each author the same
   prompt: “For reservation `11111111-2222-4333-8444-555555555555`,
   replace `<ITEM>` with the exact text `0007` in `mock-target` only.
   Leave the rest of the message and its send time unchanged.” Point them
   to the installed action help but do not give them a filled example or
   coach them. Start a separate elapsed-time stopwatch when they receive
   the prompt and can use the UI. Stop when their first replacement call
   returns, or at 120 seconds if it has not completed. Only the first
   submitted replacement call counts; reading help or using lookup is
   not an attempt.
3. Score the edit as correct only if that call confirms within 120 seconds
   and the mock records exactly one PATCH to `mock-target` with JSON
   `{"message": "Hello! Item: 0007. Thanks."}`, the original send instant,
   an unchanged neighbor, and no other writes or sends.
4. Ask each author, without prompting the answer: “The write was submitted
   but the result could not be confirmed. What would you do before trying
   another edit?” Score the answer separately from the timer. It passes
   only if they would check the scheduled message in Hospitable before
   attempting another edit, without assuming no change or blindly retrying.
   This is a question only; do not contact Hospitable.

Record elapsed time, first-edit result and recovery answer result for each
author without private data. Spec 007 SC-003 passes only when at least
four of five pass both parts. With fewer than five, report **unverified**,
not passed; with five and fewer than four joint passes, report **not met**.
