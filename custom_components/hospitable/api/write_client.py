# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Write-capable Hospitable API client, isolated in its own module.

Spec 001 made writes structurally impossible because no client could
issue one. Spec 002 needs a POST for messaging, so the capability lives
in a SEPARATE module and a SEPARATE class that nothing on the polling
path imports (research.md D-01). Importing this module is the visible,
greppable, statically checkable act that grants write access.

Immediate sends use the tolerant POST path. Scheduled-message edits and
reschedules use a separate one-field PATCH and require strict confirmation.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from functools import partial
from typing import Any
from urllib.parse import quote

import httpx2 as httpx

from custom_components.hospitable.api.auth import TokenProvider, build_auth_headers
from custom_components.hospitable.api.client import HospitableApiClient
from custom_components.hospitable.api.const import (
    BASE_URL,
    RESERVATION_SCHEDULED_MESSAGES_PATH,
    SCHEDULED_MESSAGE_PATH,
)
from custom_components.hospitable.api.exceptions import (
    HospitableConnectionError,
    HospitableRequestValidationError,
    HospitableResponseError,
    HospitableScheduleAdmissionError,
    HospitableScheduleIndeterminateError,
    HospitableSchedulePreflightError,
)
from custom_components.hospitable.api.responses import parse_error_envelope
from custom_components.hospitable.api.schedule_transport import ScheduleUpdateTransport
from custom_components.hospitable.api.scheduled_message_updates import (
    EditConfirmation,
    ReplacementConfirmation,
    RescheduleConfirmation,
    ScheduleConfirmation,
    confirmed_time,
)
from custom_components.hospitable.api.scheduled_messages import (
    SCHEDULE_REJECTIONS,
    ScheduleCooldown,
    ScheduledMessage,
    ScheduleExecutor,
    ScheduleMode,
    exact_utc_seconds,
    redacted_body,
    schedule_status_error,
)
from custom_components.hospitable.api.scheduled_messages import (
    _decode as decode_schedule,
)

# 400 and 422 are user-fixable request problems carrying a Laravel
# envelope; every other status is classified by the inherited logic.
VALIDATION_STATUSES = frozenset({400, 422})


@dataclass(frozen=True, slots=True)
class WriteResult:
    """The outcome of one write request."""

    status_code: int
    data: dict[str, Any]
    headers: dict[str, str]


class HospitableWriteClient(HospitableApiClient):
    """Hospitable client that can also issue write requests."""

    def __init__(
        self,
        token_provider: TokenProvider,
        http_client: httpx.AsyncClient,
        *,
        base_url: str = BASE_URL,
        schedule_executor: ScheduleExecutor | None = None,
        schedule_cooldown: ScheduleCooldown | None = None,
    ) -> None:
        """Attach update-only capability and cooldown to the selected session."""
        super().__init__(
            token_provider,
            http_client,
            base_url=base_url,
            schedule_executor=schedule_executor,
        )
        self._schedule = ScheduleUpdateTransport(
            token_provider,
            http_client,
            self._base_url,
            schedule_executor,
            schedule_cooldown,
        )

    async def get_schedule_for_update(
        self,
        reservation_uuid: str,
        *,
        admit: Callable[[], None] | None = None,
        include_message: bool = False,
    ) -> tuple[ScheduledMessage, ...]:
        """Read scoped update evidence without resetting the update streak."""
        endpoint = RESERVATION_SCHEDULED_MESSAGES_PATH
        response = await self._schedule.request(
            "GET", endpoint.format(uuid=reservation_uuid), endpoint, admit=admit
        )
        if response is None:
            raise HospitableSchedulePreflightError(
                "Could not reach the reservation schedule", endpoint=endpoint
            )
        status = response.status_code
        if status == 429:
            raise self._schedule.cooldown.throttle(response, endpoint)
        if status in SCHEDULE_REJECTIONS:
            raise schedule_status_error(response, endpoint)
        decoder = (
            partial(decode_schedule, mode=ScheduleMode.REPLACEMENT)
            if include_message
            else decode_schedule
        )
        result = (
            await self._schedule.executor(decoder, response) if status == 200 else None
        )
        if result is None:
            raise HospitableResponseError(
                "Hospitable returned an unavailable or incomplete schedule",
                status=status,
                endpoint=endpoint,
                body=redacted_body(response),
            )
        return result

    async def edit_scheduled_message(
        self, identifier: str, message: str, *, admit: Callable[[], None] | None = None
    ) -> None:
        """Replace only the scheduled text and require an exact echo."""
        await self._patch_schedule(
            identifier, {"message": message}, EditConfirmation(message), admit
        )

    async def replace_scheduled_message_text(
        self,
        identifier: str,
        message: str,
        *,
        original_instant: Fraction,
        admit: Callable[[], None] | None = None,
    ) -> None:
        """Submit only text and require the original time to remain strictly future."""

        def admit_replacement() -> None:
            """Verify the pinned account and exact time after preparing the request."""
            if admit is not None:
                admit()
            if original_instant <= exact_utc_seconds(datetime.now(UTC)):
                raise HospitableScheduleAdmissionError(
                    "Original scheduled-message send time has arrived",
                    endpoint=SCHEDULED_MESSAGE_PATH,
                )

        await self._patch_schedule(
            identifier,
            {"message": message},
            ReplacementConfirmation(message, original_instant),
            admit_replacement,
        )

    async def reschedule_scheduled_message(
        self,
        identifier: str,
        local_minute: str,
        *,
        verified_zone: str,
        requested_utc: datetime,
        admit: Callable[[], None] | None = None,
    ) -> None:
        """Replace only the local send minute and require the verified instant."""
        await self._patch_schedule(
            identifier,
            {"scheduled_for": local_minute},
            RescheduleConfirmation(verified_zone, requested_utc),
            admit,
        )

    async def _patch_schedule(
        self,
        identifier: str,
        payload: dict[str, str],
        expected: ScheduleConfirmation,
        admit: Callable[[], None] | None,
    ) -> None:
        """Prepare and admit one PATCH; classify only authoritative outcomes."""
        endpoint = SCHEDULED_MESSAGE_PATH
        segment = _schedule_id_segment(identifier)
        if not segment or not all(value.strip() for value in payload.values()):
            raise HospitableScheduleAdmissionError(
                "Invalid scheduled-message request fields", endpoint=endpoint
            )
        response = await self._schedule.request(
            "PATCH", endpoint.format(id=segment), endpoint, admit=admit, payload=payload
        )
        if response is not None:
            status = response.status_code
            if status == 429:
                raise self._schedule.cooldown.throttle(response, endpoint)
            if status in SCHEDULE_REJECTIONS:
                self._schedule.cooldown.complete()
                raise schedule_status_error(response, endpoint)
            if status == 200:
                instant = await self._schedule.executor(
                    partial(confirmed_time, identifier=identifier, expected=expected),
                    response,
                )
                if instant is not None and _still_future(instant):
                    self._schedule.cooldown.complete()
                    return
        raise HospitableScheduleIndeterminateError(
            "Hospitable did not confirm the scheduled-message update",
            status=response.status_code if response is not None else None,
            endpoint=endpoint,
            body=redacted_body(response) if response is not None else "",
        )

    async def _post(self, path: str, *, json: dict[str, Any]) -> WriteResult:
        """Issue one authenticated POST request.

        Args:
            path: API path, relative to the base URL.
            json: JSON request body.

        Returns:
            The status code, parsed body, and response headers. Headers
            are returned because the messages endpoint reports the
            authoritative rate-limit state there.

        Raises:
            HospitableConnectionError: The request could not be sent.
            HospitableRequestValidationError: Upstream returned 400/422.
        """
        try:
            response = await self._http.post(
                f"{self._base_url}{path}",
                json=json,
                headers=await build_auth_headers(self._token_provider),
            )
        except httpx.RequestError as exc:
            raise HospitableConnectionError(
                "Could not reach the Hospitable API", endpoint=path
            ) from exc
        if response.status_code in VALIDATION_STATUSES:
            envelope = parse_error_envelope(_decode(response))
            raise HospitableRequestValidationError(
                envelope.reason_phrase or "Hospitable rejected the request",
                field_messages=envelope.field_messages(),
                status=response.status_code,
                endpoint=path,
            )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            self._raise_for_status(exc.response, path)
        return WriteResult(
            status_code=response.status_code,
            data=_decode(response),
            headers={key.lower(): value for key, value in response.headers.items()},
        )


def _decode(response: httpx.Response) -> dict[str, Any]:
    """Decode a JSON body, tolerating an empty or non-object one.

    Args:
        response: Response to decode.

    Returns:
        The decoded object, or an empty mapping. A 202 acceptance may
        legitimately carry no body at all (OQ-001 is unverified), so an
        undecodable body is not treated as a failure here.
    """
    try:
        parsed = response.json()
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _still_future(instant: datetime | Fraction) -> bool:
    """Check confirmation against a fresh UTC cutoff at the original precision."""
    now = datetime.now(UTC)
    if isinstance(instant, Fraction):
        return instant > exact_utc_seconds(now)
    return instant > now


def _schedule_id_segment(identifier: str) -> str:
    """Percent-encode an opaque identifier once, including dot-only segments."""
    if identifier in {".", ".."}:
        return "%2E" * len(identifier)
    try:
        return quote(identifier, safe="") if identifier.strip() else ""
    except UnicodeError:
        return ""
