# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Private types and confirmation for one-field scheduled-message updates."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx2 as httpx

from custom_components.hospitable.api.scheduled_messages import parse_schedule_row


@dataclass(frozen=True, slots=True)
class EditConfirmation:
    """Require the exact transient text echo for a text-only PATCH."""

    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RescheduleConfirmation:
    """Require the exact preflight zone and requested instant for a time update."""

    zone: str
    instant: datetime


def confirmed_time(
    response: httpx.Response,
    *,
    identifier: str,
    expected: EditConfirmation | RescheduleConfirmation,
) -> datetime | None:
    """Return only the pending scheduled instant on a matching confirmation."""
    try:
        payload = response.json()
        row = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(row, dict):
            return None
        parsed = parse_schedule_row(row)
        if (
            parsed.id != identifier
            or parsed.failed
            or parsed.sent_at is not None
            or parsed.cancelled_at is not None
        ):
            return None
        instant = parsed.scheduled_for.astimezone(UTC)
        if isinstance(expected, EditConfirmation):
            echo = row.get("message")
            matches = isinstance(echo, str) and echo == expected.text
        else:
            matches = parsed.timezone == expected.zone and instant == expected.instant
        return instant if matches else None
    except ValueError, OverflowError, RecursionError:
        return None
