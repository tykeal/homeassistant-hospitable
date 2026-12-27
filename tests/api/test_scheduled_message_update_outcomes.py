# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Test confirmation, typed errors, and HTTP logging of scheduled updates."""

import logging
import traceback

import httpx2 as httpx
import pytest

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableForbiddenError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableResponseError,
    HospitableScheduleIndeterminateError,
    HospitableSchedulePreflightError,
    HospitableScopeError,
)
from custom_components.hospitable.api.write_client import HospitableWriteClient
from tests.api.test_scheduled_message_updates import INSTANT, MINUTE, PENDING, TEXT
from tests.api.test_scheduled_messages import ROW, UUID

IDENTIFIER = " mock-private-update/id? "
PROVIDER = "mock-provider-private-message"
UPDATE_URL = f"{BASE_URL}/scheduled-messages/%20mock-private-update%2Fid%3F%20"
ROW_DATA = PENDING | {"id": IDENTIFIER, "message": TEXT}
ROW_WITHOUT_TEXT = {key: value for key, value in ROW_DATA.items() if key != "message"}


@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (200, {}),
        (200, {"data": []}),
        (200, {"data": ROW_WITHOUT_TEXT}),
        (200, {"data": ROW_DATA | {"message": None}}),
        (200, {"data": ROW_DATA | {"message": TEXT.strip()}}),
        (200, {"data": ROW_DATA | {"id": "mock-other-id"}}),
        (200, {"data": ROW_DATA | {"timezone": "Invalid/Mock"}}),
        (200, {"data": ROW_DATA | {"failed": 0}}),
        (200, {"data": ROW_DATA | {"failed": True}}),
        (200, {"data": ROW_DATA | {"sent_at": PENDING["scheduled_for"]}}),
        (200, {"data": ROW_DATA | {"cancelled_at": PENDING["scheduled_for"]}}),
        (200, {"data": ROW_DATA | {"scheduled_for": "2099-01-01T00:00:00"}}),
        (200, {"data": ROW_DATA | {"scheduled_for": "2000-01-01T00:00:00Z"}}),
        (202, {"data": ROW_DATA}),
        (307, {}),
        (500, {}),
        (None, {}),
    ],
)
async def test_indeterminate_patch_has_no_replay_or_raw_context(
    caplog: pytest.LogCaptureFixture,
    synthetic_token: str,
    status: int | None,
    payload: dict[str, object],
) -> None:
    """An unconfirmed write is not a definite rejection, readback, or retry."""
    caplog.set_level(logging.DEBUG)
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Return an unconfirmed reply or simulate a lost reply after dispatch."""
        calls.append(str(request.url))
        logging.getLogger("httpcore2.http11").debug(
            "mock wire trace %s %s %s", request.url, request.headers, request.content
        )
        if status is None:
            raise httpx.ReadTimeout(f"{request.url} {PROVIDER}", request=request)
        return httpx.Response(
            status,
            json=payload | {"extra": PROVIDER},
            headers={"Location": UPDATE_URL, "X-Mock-Private": synthetic_token},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        with pytest.raises(HospitableScheduleIndeterminateError) as caught:
            await client.edit_scheduled_message(IDENTIFIER, TEXT)

    exc = caught.value
    assert calls == [UPDATE_URL]
    assert exc.status == status
    assert exc.endpoint == "/scheduled-messages/{id}"
    assert exc.body in ("", "[redacted]")
    assert exc.__context__ is exc.__cause__ is None
    observed = f"{vars(exc)} {traceback.format_exception(exc)} {caplog.text}"
    for private in (IDENTIFIER, UPDATE_URL, PROVIDER, synthetic_token, TEXT):
        assert private not in observed


@pytest.mark.parametrize(
    ("status", "reason", "error"),
    [
        (400, "validation", HospitableRequestValidationError),
        (404, "missing", HospitableNotFoundError),
        (401, "unauthorized", HospitableAuthError),
        (403, "Invalid scope(s) provided.", HospitableScopeError),
        (403, "not permitted", HospitableForbiddenError),
        (429, "rate limited", HospitableRateLimitError),
    ],
)
async def test_definite_patch_rejections(
    caplog: pytest.LogCaptureFixture,
    synthetic_token: str,
    status: int,
    reason: str,
    error: type[Exception],
) -> None:
    """Classify only known rejections and discard private provider details."""
    caplog.set_level(logging.INFO)
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Return one provider rejection containing synthetic secret data."""
        seen.append(str(request.url))
        return httpx.Response(
            status,
            json={"reason_phrase": reason, "message": PROVIDER},
            headers={"Retry-After": "3", "X-Mock-Private": synthetic_token},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        with pytest.raises(error) as caught:
            await client.edit_scheduled_message(IDENTIFIER, TEXT)
    assert seen == [UPDATE_URL]
    assert caught.value.__context__ is caught.value.__cause__ is None
    for private in (PROVIDER, UPDATE_URL, synthetic_token, TEXT):
        assert private not in f"{caught.value} {vars(caught.value)} {caplog.text}"


@pytest.mark.parametrize(
    ("returned_time", "zone", "matches"),
    [
        ("2099-07-01T19:30:00Z", "America/New_York", True),
        ("2099-07-01T19:31:00Z", "America/New_York", False),
        ("2099-07-01T19:30:00Z", "US/Eastern", False),
    ],
)
async def test_reschedule_confirmation_ignores_text(
    synthetic_token: str, returned_time: str, zone: str, matches: bool
) -> None:
    """Require the requested instant and verified zone, not a text echo."""

    def respond(_request: httpx.Request) -> httpx.Response:
        """Echo a potentially different offset, instant, and zone."""
        return httpx.Response(
            200,
            json={
                "data": PENDING
                | {"id": IDENTIFIER, "scheduled_for": returned_time, "timezone": zone}
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)

        async def update() -> None:
            """Submit the same verified target for each response variant."""
            await client.reschedule_scheduled_message(
                IDENTIFIER,
                MINUTE,
                verified_zone="America/New_York",
                requested_utc=INSTANT,
            )

        if matches:
            await update()
        else:
            with pytest.raises(HospitableScheduleIndeterminateError):
                await update()


async def test_preflight_hides_url_but_unrelated_client_logs(
    caplog: pytest.LogCaptureFixture, synthetic_token: str
) -> None:
    """Suppress real HTTP client log records only for the sensitive operation."""
    caplog.set_level(logging.DEBUG)
    unrelated = "https://example.invalid/mock-unrelated"

    def respond(request: httpx.Request) -> httpx.Response:
        """Return a synthetic complete schedule and an unrelated response."""
        logging.getLogger("httpcore2.http11").debug("mock wire trace %s", request.url)
        if str(request.url) == unrelated:
            return httpx.Response(200)
        assert request.headers["Authorization"] == f"Bearer {synthetic_token}"
        return httpx.Response(200, json={"data": [ROW | {"message": PROVIDER}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        await client.get_schedule_for_update(UUID)
        await session.get(unrelated)
    assert UUID not in caplog.text
    assert PROVIDER not in caplog.text
    assert synthetic_token not in caplog.text
    assert unrelated in caplog.text


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (None, HospitableSchedulePreflightError),
        (400, HospitableRequestValidationError),
        (401, HospitableAuthError),
        (403, HospitableForbiddenError),
        (404, HospitableNotFoundError),
        (307, HospitableResponseError),
        (500, HospitableResponseError),
    ],
)
async def test_preflight_failure_is_safe_and_never_writes(
    caplog: pytest.LogCaptureFixture,
    synthetic_token: str,
    status: int | None,
    error: type[Exception],
) -> None:
    """Preflight failures retain no raw transport details and dispatch once."""
    caplog.set_level(logging.DEBUG)
    calls: list[str] = []
    admitted = False

    def admit() -> None:
        """Confirm selected-account admission occurs before the request."""
        nonlocal admitted
        assert not calls
        admitted = True

    def respond(request: httpx.Request) -> httpx.Response:
        """Return an unsafe provider body or transport exception on GET."""
        assert admitted
        calls.append(request.method)
        if status is None:
            raise httpx.ReadTimeout(f"{request.url} {PROVIDER}", request=request)
        return httpx.Response(
            status, json={"message": PROVIDER}, headers={"Location": UPDATE_URL}
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        with pytest.raises(error) as caught:
            await client.get_schedule_for_update(UUID, admit=admit)
    assert calls == ["GET"]
    exc = caught.value
    assert exc.__context__ is exc.__cause__ is None
    observed = f"{vars(exc)} {traceback.format_exception(exc)} {caplog.text}"
    for private in (UUID, UPDATE_URL, PROVIDER, synthetic_token):
        assert private not in observed
