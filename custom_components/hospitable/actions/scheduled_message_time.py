# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify reservation-local scheduled-message times without guessing."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.exceptions import ServiceValidationError

from custom_components.hospitable.api.scheduled_messages import ScheduledMessage

_LOCAL_MINUTE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2} (?:[01][0-9]|2[0-3]):[0-5][0-9]"
)


def parse_local_minute(value: object) -> datetime:
    """Parse only the documented ASCII local minute before doing remote work."""
    minute = _parse_minute(value)
    if minute is None:
        raise ServiceValidationError(
            "No update submitted. Provide new_send_time in YYYY-MM-DD HH:MM format."
        )
    return minute


def _parse_minute(value: object) -> datetime | None:
    """Check wire grammar and calendar validity with no input in errors."""
    if isinstance(value, str) and _LOCAL_MINUTE.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


@dataclass(frozen=True, slots=True)
class VerifiedScheduleTime:
    """Keep the verified zone and instants for only the current action."""

    zone: str
    original_utc: datetime
    requested_utc: datetime

    def admit(self) -> None:
        """Check both instants against the current clock without awaiting."""
        now = datetime.now(UTC)
        if self.original_utc <= now:
            raise ServiceValidationError(
                "No update submitted. The message is not editable; "
                "look up the pending schedule again."
            )
        if self.requested_utc <= now:
            raise ServiceValidationError(
                "No update submitted. Choose a strictly future reservation-local time."
            )


def _verified_instants(
    row: ScheduledMessage, minute: datetime
) -> tuple[datetime, set[datetime]] | None:
    """Check the old zone evidence and enumerate UTC round-trips off-loop."""
    # The upstream literal UTC is also emitted as a fallback for a missing zone.
    if row.timezone == "UTC":
        return None
    try:
        zone = ZoneInfo(row.timezone)
        original = row.scheduled_for.astimezone(UTC)
        if original.astimezone(zone).utcoffset() != row.scheduled_for.utcoffset():
            return None
    except ZoneInfoNotFoundError, ValueError, OverflowError:
        return None
    candidates = set()
    for fold in (0, 1):
        candidate = minute.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == minute:
            candidates.add(candidate)
    return original, candidates


def verify_schedule_time(
    rows: tuple[ScheduledMessage, ...], identifier: str, minute: datetime
) -> VerifiedScheduleTime:
    """Match a single pending row and require one representable local instant."""
    matches = [row for row in rows if row.id == identifier]
    if len(matches) != 1:
        raise ServiceValidationError(
            "No update submitted. Use the reservation and exact message ID "
            "from the same lookup."
        )
    row = matches[0]
    if row.sent_at is not None or row.cancelled_at is not None or row.failed:
        raise ServiceValidationError(
            "No update submitted. The message is not editable; "
            "look up the pending schedule again."
        )
    try:
        verified = _verified_instants(row, minute)
    except OverflowError:
        verified = None
        guidance = "Choose a representable, unambiguous reservation-local time."
    else:
        guidance = "The reservation time zone could not be verified in Hospitable."
    if verified is None:
        raise ServiceValidationError(f"No update submitted. {guidance}")
    original, candidates = verified
    if len(candidates) != 1:
        boundary = "skipped" if not candidates else "repeated"
        raise ServiceValidationError(
            f"No update submitted. That local minute is {boundary} by a time zone "
            "transition; choose an unambiguous reservation-local time."
        )
    return VerifiedScheduleTime(row.timezone, original, candidates.pop())
