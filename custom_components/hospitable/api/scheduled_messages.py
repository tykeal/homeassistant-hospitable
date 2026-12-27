# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Strict v2 scheduled-message decoding and per-client admission."""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from fractions import Fraction
from functools import cache
from random import uniform
from time import monotonic
from time import time as utc_timestamp
from typing import Protocol
from zoneinfo import available_timezones

import httpx2 as httpx

from custom_components.hospitable.api.const import RESERVATION_SCHEDULED_MESSAGES_PATH
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableConnectionError,
    HospitableError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableResponseError,
)
from custom_components.hospitable.api.responses import classify_403
from custom_components.hospitable.api.retry import MAX_BACKOFF, backoff_delay

_PATH = RESERVATION_SCHEDULED_MESSAGES_PATH
SCHEDULE_REJECTIONS = frozenset({400, 401, 403, 404})
_DATE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt](?:[01][0-9]|2[0-3]):[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_NEXT_LINK = re.compile(r""";\s*rel\s*=\s*(?:"[^"]*\bnext\b[^"]*"|next\b)""", re.I)
_ASCTIME = re.compile(
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) "
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) "
    r"(?: [1-9]|[0-9]{2}) [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}"
)


@dataclass(frozen=True, slots=True)
class ScheduledMessage:
    """An opaque resource ID and the typed state used to classify one row."""

    id: str
    scheduled_for: datetime
    sent_at: datetime | None
    cancelled_at: datetime | None
    failed: bool
    timezone: str


type _Schedule = tuple[ScheduledMessage, ...] | None


class ScheduleExecutor(Protocol):
    """Run a schedule response decoder off the event loop."""

    def __call__[T](
        self, decoder: Callable[[httpx.Response], T], response: httpx.Response, /
    ) -> Awaitable[T]:
        """Return the decoder's result."""
        ...


@cache
def _iana_zones() -> set[str]:
    """Read the installed IANA names off the event loop and cache the vocabulary."""
    return available_timezones()


def _date_time(value: object) -> datetime:
    """Decode an RFC 3339 timestamp or raise ValueError."""
    if not isinstance(value, str) or not _DATE_TIME.fullmatch(value):
        raise ValueError("Expected an offset-aware timestamp")
    return datetime.fromisoformat(value.upper())


def _optional_time(value: object) -> datetime | None:
    """Decode a timestamp, treating both missing and null values as absent."""
    return None if value is None else _date_time(value)


def parse_schedule_row(row: object) -> ScheduledMessage:
    """Validate one row and discard all contextual provider data."""
    if not isinstance(row, dict):
        raise ValueError("Expected an object row")
    identifier = row.get("id")
    zone = row.get("timezone")
    failed = row.get("failed")
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("Expected a nonempty message ID")
    if not isinstance(zone, str) or zone not in _iana_zones():
        raise ValueError("Expected an IANA timezone")
    if not isinstance(failed, bool):
        raise ValueError("Expected a boolean failure state")
    return ScheduledMessage(
        identifier,
        _date_time(row.get("scheduled_for")),
        _optional_time(row.get("sent_at")),
        _optional_time(row.get("cancelled_at")),
        failed,
        zone,
    )


def _partial(
    payload: dict[str, object], headers: httpx.Headers, row_count: int
) -> bool:
    """Identify truncation without following any provider links."""
    if "Content-Range" in headers or _NEXT_LINK.search(headers.get("Link", "")):
        return True
    for metadata in (
        payload,
        *(payload.get(key) for key in ("links", "meta", "pagination")),
    ):
        if not isinstance(metadata, dict):
            continue
        if (
            metadata.get("truncated")
            or metadata.get("next")
            or metadata.get("next_page_url")
            or metadata.get("has_more")
            or _inconsistent_counters(metadata, row_count)
        ):
            return True
    return False


def _inconsistent_counters(metadata: dict[str, object], row_count: int) -> bool:
    """Require any recognized counters to describe the complete first page."""
    expected = {"current_page": 1, "last_page": 1, "total": row_count}
    return any(
        type(metadata[key]) is not int or metadata[key] != value
        for key, value in expected.items()
        if key in metadata
    )


def _decode(response: httpx.Response) -> _Schedule:
    """Return complete typed metadata, or no result for invalid provider data."""
    try:
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        rows = payload.get("data")
        if not isinstance(rows, list) or _partial(payload, response.headers, len(rows)):
            return None
        return tuple(parse_schedule_row(row) for row in rows)
    except ValueError, OverflowError, RecursionError:
        return None


def _retry_wait(value: str | None) -> float | int | None:
    """Return uncapped valid Retry-After seconds or HTTP-date timing."""
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return int(value.lstrip("0") or "0") if math.isfinite(float(value)) else None
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is None and _ASCTIME.fullmatch(value):
            deadline = deadline.replace(tzinfo=UTC)
        if deadline.utcoffset() != UTC.utcoffset(None):
            return None
        seconds = deadline.timestamp() - utc_timestamp()
    except TypeError, ValueError, OverflowError, OSError:
        return None
    return seconds if seconds >= 0 else None


def schedule_status_error(response: httpx.Response, endpoint: str) -> HospitableError:
    """Map the original status to a fixed typed error with no raw detail."""
    status = response.status_code
    if status == 400:
        error_type: type[HospitableError] = HospitableRequestValidationError
        message = "Hospitable rejected the scheduled-message request"
    elif status == 401:
        error_type = HospitableAuthError
        message = "Hospitable token was rejected"
    elif status == 403:
        try:
            payload = response.json()
        except ValueError, RecursionError:
            payload = None
        error_type = classify_403(payload if isinstance(payload, dict) else None)
        message = "Hospitable denied access to scheduled messages"
    elif status == 404:
        error_type = HospitableNotFoundError
        message = "Schedule not found in the selected account"
    elif 200 <= status < 300:
        error_type = HospitableResponseError
        message = "Hospitable did not return a complete schedule"
    else:
        error_type = HospitableConnectionError
        message = "Hospitable scheduled-message request failed"
    return error_type(
        message, status=status, endpoint=endpoint, body=redacted_body(response)
    )


def redacted_body(response: httpx.Response) -> str:
    """Signal body presence without retaining any content."""
    return "[redacted]" if response.content else ""


class ScheduleCooldown:
    """Update-only monotonic deadline and fallback streak for one account."""

    def __init__(self) -> None:
        """Start with no wait or fallback history."""
        self._deadline = Fraction()
        self._attempt = 0

    def admit(self, endpoint: str) -> None:
        """Raise a safe rate-limit error if a request must not be dispatched."""
        remaining = self._deadline - Fraction(monotonic())
        if remaining > 0:
            raise HospitableRateLimitError(
                "Scheduled-message updates are cooling down",
                retry_after=float(remaining),
                status=None,
                endpoint=endpoint,
            )

    def complete(self) -> None:
        """Reset the fallback streak without shortening a concurrent wait."""
        self._attempt = 0

    def throttle(
        self, response: httpx.Response, endpoint: str
    ) -> HospitableRateLimitError:
        """Record a throttled update leg without retaining response details."""
        wait = _retry_wait(response.headers.get("Retry-After"))
        if wait is None:
            wait = _reset_wait(response.headers.get("X-RateLimit-Reset"))
        if wait is None:
            base = backoff_delay(self._attempt)
            wait = uniform(base / 2, base)
            if base < MAX_BACKOFF:
                self._attempt += 1
        # Keep the exact monotonic sum for admission. Converting the remaining
        # delay for guidance never feeds rounding back into that deadline.
        now = Fraction(monotonic())
        self._deadline = max(self._deadline, now + Fraction(wait))
        return HospitableRateLimitError(
            "Hospitable scheduled-message rate limit reached",
            retry_after=float(self._deadline - now),
            endpoint=endpoint,
            body=redacted_body(response),
        )


def _reset_wait(value: str | None) -> float | None:
    """Interpret Hospitable's finite, unexpired epoch-seconds reset guidance."""
    if value is None:
        return None
    try:
        wait = float(value) - utc_timestamp()
    except ValueError:
        return None
    return wait if math.isfinite(wait) and wait >= 0 else None


class ScheduledMessageLookup:
    """Read scheduled messages with transient cooldown for one loaded client."""

    def __init__(self, executor: ScheduleExecutor | None = None) -> None:
        """Use the supplied executor and start with no cooldown."""
        self._executor: ScheduleExecutor = (
            asyncio.to_thread if executor is None else executor
        )
        self._deadline = 0.0
        self._attempt = 0

    async def get(
        self,
        reservation_uuid: str,
        request: Callable[[str], Awaitable[httpx.Response]],
    ) -> tuple[ScheduledMessage, ...]:
        """Admit one GET or raise a sanitized error, without replay or paging."""
        remaining = self._deadline - monotonic()
        if remaining > 0:
            raise HospitableRateLimitError(
                "Scheduled-message lookup is cooling down",
                retry_after=remaining,
                endpoint=_PATH,
            )
        try:
            response = await request(_PATH.format(uuid=reservation_uuid))
        except httpx.RequestError:
            response = None
        if response is None:
            raise HospitableConnectionError(
                "Could not reach the Hospitable API", endpoint=_PATH
            )

        body = redacted_body(response)
        if response.status_code == 429:
            raise self._throttle(response.headers.get("Retry-After"), body)
        if response.status_code != 200:
            if response.status_code == 404:
                self._attempt = 0
            raise schedule_status_error(response, _PATH)

        # IANA vocabulary initialization scans installed tzdata files.
        result = await self._executor(_decode, response)
        if result is None:
            raise HospitableResponseError(
                "Hospitable returned an invalid or incomplete schedule",
                status=200,
                endpoint=_PATH,
                body=body,
            )
        self._attempt = 0
        return result

    def _throttle(self, header: str | None, body: str) -> HospitableRateLimitError:
        """Set the cooldown from authoritative timing or bounded jittered fallback."""
        wait = _retry_wait(header)
        if wait is None:
            base = backoff_delay(self._attempt)
            wait = uniform(base / 2, base)
            if base < MAX_BACKOFF:
                self._attempt += 1
        now = monotonic()
        self._deadline = max(self._deadline, now + wait)
        return HospitableRateLimitError(
            "Hospitable scheduled-message rate limit reached",
            retry_after=self._deadline - now,
            endpoint=_PATH,
            body=body,
        )
