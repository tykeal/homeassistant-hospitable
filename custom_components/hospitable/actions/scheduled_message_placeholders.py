# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Pure target selection and original-span edits for scheduled messages."""

from collections.abc import Sequence
from fractions import Fraction

from custom_components.hospitable.api.scheduled_messages import ScheduledMessage


class PlaceholderPreparationError(ValueError):
    """Carry only fixed, caller-safe guidance for an unsafe edit."""


def _pending_after(row: ScheduledMessage, cutoff: Fraction) -> bool:
    """Require affirmative pending state and an exact future send instant."""
    instant = row.exact_scheduled_for
    return (
        row.sent_at is None
        and row.cancelled_at is None
        and not row.failed
        and instant is not None
        and instant > cutoff
    )


def _readable_body(row: ScheduledMessage) -> str | None:
    """Return body evidence only when it can be encoded as UTF-8."""
    body = row.message
    if body is None or row.message_malformed:
        return None
    try:
        body.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return body


def select_explicit_target(
    rows: Sequence[ScheduledMessage],
    identifier: str,
    markers: Sequence[str],
    cutoff: Fraction,
) -> ScheduledMessage:
    """Select exactly the supplied ID, counting even inactive occurrences."""
    matches = [row for row in rows if row.id == identifier]
    if len(matches) != 1 or not _pending_after(matches[0], cutoff):
        raise PlaceholderPreparationError(
            "Verify that the selected ID identifies one pending message."
        )
    chosen = matches[0]
    body = _readable_body(chosen)
    if body is None or not all(marker in body for marker in markers):
        raise PlaceholderPreparationError(
            "Check that the selected message has readable text with all markers."
        )
    return chosen


def apply_literal_replacements(body: str, pairs: Sequence[tuple[str, str]]) -> str:
    """Apply each non-overlapping occurrence found in the unchanged body."""
    spans: list[tuple[int, int, str]] = []
    for marker, value in pairs:
        start = body.find(marker)
        if not marker or start == -1:
            raise PlaceholderPreparationError(
                "Check that every marker occurs in the message."
            )
        while start != -1:
            spans.append((start, start + len(marker), value))
            start = body.find(marker, start + 1)

    pieces: list[str] = []
    cursor = 0
    for start, end, value in sorted(spans):
        if start < cursor:
            raise PlaceholderPreparationError(
                "Use markers whose occurrences do not overlap."
            )
        pieces.extend((body[cursor:start], value))
        cursor = end
    pieces.append(body[cursor:])
    result = "".join(pieces)
    if not result.strip():
        raise PlaceholderPreparationError(
            "Keep some non-whitespace text in the edited message."
        )
    return result
