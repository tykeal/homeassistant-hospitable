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
response and error rules. After green CI, use a mocked schedule and
the action help for the spec 007 SC-003 test: at least four of five
automation authors complete the correct edit on their first attempt
within two minutes and explain what to do if confirmation fails.
