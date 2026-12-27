# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify mocked schedule transport, transient cooldown and privacy boundaries."""

import asyncio
import logging
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import format_datetime
from math import inf, nextafter

import httpx2 as httpx
import pytest
import respx

from custom_components.hospitable.api import scheduled_messages
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.client import HospitableApiClient
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableConnectionError,
    HospitableError,
    HospitableForbiddenError,
    HospitableRateLimitError,
    HospitableScheduleIndeterminateError,
    HospitableSchedulePreflightError,
)
from custom_components.hospitable.api.scheduled_messages import ScheduleCooldown
from custom_components.hospitable.api.write_client import HospitableWriteClient
from tests.api.test_scheduled_message_placeholder_patch import (
    ID,
    ORIGINAL,
    ROW,
    TEXT,
    URL,
)
from tests.api.test_scheduled_messages import UUID

READ_URL = f"{BASE_URL}/reservations/{UUID}/scheduled-messages"
UNRELATED = "https://example.invalid/unrelated-request"
PRIVATE = "synthetic-private-wire-value"
WALL = 1_800_000_000


@pytest.fixture
def transport_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Fix wall time and let tests move monotonic time without sleeping."""
    clock = [100.0]
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: clock[0])
    monkeypatch.setattr(scheduled_messages, "utc_timestamp", lambda: WALL)
    monkeypatch.setattr(scheduled_messages, "uniform", lambda low, high: low)
    return clock


class _CountingToken:
    """A token provider that records how many requests were prepared."""

    def __init__(self, value: str) -> None:
        """Keep a synthetic token for this client only."""
        self.value = value
        self.calls = 0

    async def get_token(self) -> str:
        """Record preparation and return the selected account's token."""
        self.calls += 1
        return self.value


class _ThrottleDuringAuth(_CountingToken):
    """Install the selected entry's cooldown during token preparation."""

    def __init__(self, value: str, cooldown: ScheduleCooldown, endpoint: str) -> None:
        """Keep the cooldown handle for the current private leg."""
        super().__init__(value)
        self._cooldown = cooldown
        self._endpoint = endpoint

    async def get_token(self) -> str:
        """Advance the cooldown after yielding to the event loop."""
        token = await super().get_token()
        await asyncio.sleep(0)
        self._cooldown.throttle(
            httpx.Response(429, headers={"Retry-After": "30"}), self._endpoint
        )
        return token


async def _replace(client: HospitableWriteClient) -> None:
    """Invoke the exact-time replacement-only PATCH."""
    await client.replace_scheduled_message_text(  # type: ignore[attr-defined]
        ID, TEXT, original_instant=ORIGINAL
    )


def _assert_private(error: HospitableError, caplog: pytest.LogCaptureFixture) -> None:
    """Ensure a typed failure carries no private context, fields or log records."""
    assert error.__cause__ is error.__context__ is None
    assert error.trace_id is None
    observed = (
        f"{vars(error)} {error!r} {traceback.format_exception(error)} {caplog.text}"
    )
    for value in (UUID, ID, URL, PRIVATE, TEXT.strip()):
        assert value not in observed


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T007 / spec 007 FR-010, FR-011, FR-012: PATCH transport is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "get_error", "patch_error"),
    [
        (401, HospitableAuthError, HospitableAuthError),
        (403, HospitableForbiddenError, HospitableForbiddenError),
        (429, HospitableRateLimitError, HospitableRateLimitError),
        (None, HospitableSchedulePreflightError, HospitableScheduleIndeterminateError),
    ],
)
async def test_both_replacement_legs_use_safe_status_without_replay(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    status: int | None,
    get_error: type[HospitableError],
    patch_error: type[HospitableError],
) -> None:
    """The two HTTP legs retain only status and safe guidance, never raw details."""
    caplog.set_level(logging.DEBUG)

    def respond(request: httpx.Request) -> httpx.Response:
        """Emit a realistic wire record in the context of the mocked request."""
        logging.getLogger("httpcore2.http11").debug(
            "%s %s %s %s",
            request.url,
            request.headers["Authorization"],
            request.content,
            PRIVATE,
        )
        if status is None:
            raise httpx.ReadTimeout(PRIVATE, request=request) from RuntimeError(PRIVATE)
        return httpx.Response(
            status,
            json={"reason_phrase": PRIVATE},
            headers={"X-Hospitable-Trace": PRIVATE, "Retry-After": "17"},
        )

    get = respx_router.get(READ_URL).mock(side_effect=respond)
    patch = respx_router.patch(URL).mock(side_effect=respond)
    reader = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    writer = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    with pytest.raises(get_error) as read_failure:
        await reader.get_schedule_for_update(UUID, include_message=True)
    with pytest.raises(patch_error) as patch_failure:
        await _replace(writer)
    for error in (read_failure.value, patch_failure.value):
        assert error.status == status
        assert error.body == ("[redacted]" if status is not None else "")
        _assert_private(error, caplog)
        if status == 429:
            assert isinstance(error, HospitableRateLimitError)
            assert error.retry_after == 17
    assert len(respx_router.calls) == 2
    for route in (get, patch):
        assert route.call_count == 1
        assert (
            route.calls.last.request.headers["Authorization"]
            == f"Bearer {synthetic_token}"
        )
    assert synthetic_token not in caplog.text


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T007 / spec 007 FR-011, FR-012: lookup needs reset guidance and shielding",
    strict=True,
)
@pytest.mark.parametrize(
    ("headers", "wait"),
    [
        ({"Retry-After": "5", "X-RateLimit-Reset": str(WALL + 20)}, 5.0),
        (
            {
                "Retry-After": format_datetime(
                    datetime.fromtimestamp(WALL + 8, UTC), usegmt=True
                ),
                "X-RateLimit-Reset": str(WALL + 20),
            },
            8.0,
        ),
        ({"Retry-After": "inf", "X-RateLimit-Reset": str(WALL + 7)}, 7.0),
        ({"Retry-After": "-2", "X-RateLimit-Reset": str(WALL - 1)}, 0.25),
        ({"X-RateLimit-Reset": "NaN", "RateLimit-Reset": "10"}, 0.25),
    ],
)
async def test_lookup_cooldown_is_shared_by_modes_not_update_or_other_entry(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    transport_clock: list[float],
    headers: dict[str, str],
    wait: float,
) -> None:
    """Use header ordering, bounded fallback, and exact monotonic expiry."""
    caplog.set_level(logging.DEBUG)
    route = respx_router.get(READ_URL).mock(
        side_effect=[
            httpx.Response(429, headers=headers),
            httpx.Response(200, json={"data": [ROW]}),
            httpx.Response(200, json={"data": [ROW]}),
            httpx.Response(200, json={"data": [ROW]}),
        ]
    )
    provider = _CountingToken(synthetic_token)
    selected = HospitableWriteClient(provider, mock_httpx_client)
    other = HospitableApiClient(
        StaticTokenProvider("synthetic-other"), mock_httpx_client
    )
    with pytest.raises(HospitableRateLimitError) as throttled:
        await selected.get_scheduled_messages(UUID, include_message=True)
    assert throttled.value.retry_after == wait
    transport_clock[0] = nextafter(100.0 + wait, -inf)
    with pytest.raises(HospitableRateLimitError):
        await selected.get_scheduled_messages(UUID)
    for mode in (True, False):
        with pytest.raises(HospitableRateLimitError):
            await selected.get_scheduled_messages(UUID, include_message=mode)
    assert provider.calls == route.call_count == 1
    await selected.get_schedule_for_update(UUID, include_message=True)
    await other.get_scheduled_messages(UUID)
    transport_clock[0] = 100.0 + wait
    await selected.get_scheduled_messages(UUID)
    assert provider.calls == 3
    assert len(respx_router.calls) == route.call_count == 4
    assert route.calls[2].request.headers["Authorization"] == "Bearer synthetic-other"
    assert UUID not in caplog.text


@pytest.mark.xfail(
    raises=pytest.fail.Exception,
    reason="T007 / spec 007 FR-011: lookup must recheck cooldown after awaited auth",
    strict=True,
)
async def test_lookup_rechecks_cooldown_after_token_preparation(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    transport_clock: list[float],
) -> None:
    """A concurrent rate limit prevents an already-preparing lookup from sending."""
    entered = asyncio.Event()
    release = asyncio.Event()

    class FirstCallPauses(_CountingToken):
        """Let a second lookup return a 429 during the first token wait."""

        async def get_token(self) -> str:
            """Pause only the first authentication attempt."""
            value = await super().get_token()
            if self.calls == 1:
                entered.set()
                await release.wait()
            return value

    route = respx_router.get(READ_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "5"}),
            httpx.Response(200, json={"data": []}),
        ]
    )
    provider = FirstCallPauses(synthetic_token)
    client = HospitableApiClient(provider, mock_httpx_client)
    pending = asyncio.create_task(
        client.get_scheduled_messages(UUID, include_message=True)
    )
    try:
        async with asyncio.timeout(2):
            await entered.wait()
        with pytest.raises(HospitableRateLimitError):
            await client.get_scheduled_messages(UUID)
        transport_clock[0] += 1
    finally:
        release.set()
    with pytest.raises(HospitableRateLimitError) as blocked:
        await pending
    assert blocked.value.retry_after == 4
    assert blocked.value.status is None
    assert provider.calls == 2
    assert len(respx_router.calls) == route.call_count == 1


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T007 / spec 007 FR-011: replacement PATCH must honor both admission checks",
    strict=True,
)
async def test_private_legs_check_cooldown_before_and_after_auth(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
) -> None:
    """Block both legs before preparation or after authentication awaits."""
    for leg in ("GET", "PATCH"):
        cooldown = ScheduleCooldown()
        provider = _ThrottleDuringAuth(synthetic_token, cooldown, leg)
        client = HospitableWriteClient(
            provider, mock_httpx_client, schedule_cooldown=cooldown
        )
        for _ in range(2):
            with pytest.raises(HospitableRateLimitError) as blocked:
                if leg == "GET":
                    await client.get_schedule_for_update(UUID, include_message=True)
                else:
                    await _replace(client)
            assert blocked.value.status is None
            assert provider.calls == 1
            assert not respx_router.calls


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T007 / spec 007 FR-011: replacement PATCH must share spec 006 cooldown",
    strict=True,
)
async def test_preflight_does_not_reset_update_fallback_streak(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    transport_clock: list[float],
) -> None:
    """Keep fallback streak across GET and isolate shared update state per entry."""
    outcome = respx_router.patch(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "NaN"}),
            httpx.Response(200, json={"data": ROW}),
            httpx.Response(429),
        ]
    )
    get = respx_router.get(READ_URL).respond(200, json={"data": [ROW]})
    first = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    other = HospitableWriteClient(
        StaticTokenProvider("synthetic-other"), mock_httpx_client
    )
    with pytest.raises(HospitableRateLimitError) as initial:
        await _replace(first)
    assert initial.value.retry_after == 0.25
    with pytest.raises(HospitableRateLimitError):
        await first.edit_scheduled_message(ID, TEXT)
    with pytest.raises(HospitableRateLimitError):
        await first.get_schedule_for_update(UUID, include_message=True)
    assert outcome.call_count == 1 and not get.called
    await _replace(other)
    transport_clock[0] += 0.25
    await first.get_schedule_for_update(UUID, include_message=True)
    with pytest.raises(HospitableRateLimitError) as later:
        await first.edit_scheduled_message(ID, TEXT)
    assert later.value.retry_after == 0.5
    assert len(respx_router.calls) == 4
    assert outcome.calls[1].request.headers["Authorization"] == "Bearer synthetic-other"


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T007 / spec 007 FR-011: replacement completion during cooldown is missing",
    strict=True,
)
async def test_concurrent_patch_completion_keeps_new_cooldown_deadline(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    transport_clock: list[float],
) -> None:
    """A confirmation decoded during another leg's cooldown cannot shorten it."""
    entered = asyncio.Event()
    release = asyncio.Event()

    async def executor[T](
        decode: Callable[[httpx.Response], T], response: httpx.Response
    ) -> T:
        """Pause the admitted PATCH at confirmation."""
        entered.set()
        await release.wait()
        return decode(response)

    patch = respx_router.patch(URL).respond(200, json={"data": ROW})
    get = respx_router.get(READ_URL).respond(429, headers={"Retry-After": "30"})
    client = HospitableWriteClient(
        StaticTokenProvider(synthetic_token),
        mock_httpx_client,
        schedule_executor=executor,
    )
    call = client.replace_scheduled_message_text(  # type: ignore[attr-defined]
        ID, TEXT, original_instant=ORIGINAL
    )
    pending = asyncio.create_task(call)
    try:
        async with asyncio.timeout(2):
            await entered.wait()
        with pytest.raises(HospitableRateLimitError):
            await client.get_schedule_for_update(UUID, include_message=True)
        transport_clock[0] += 1
    finally:
        release.set()
    await pending
    with pytest.raises(HospitableRateLimitError) as blocked:
        await _replace(client)
    assert blocked.value.retry_after == 29
    assert len(respx_router.calls) == 2
    assert patch.call_count == get.call_count == 1


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T007 / spec 007 FR-012: standalone schedule logs lack shielding",
    strict=True,
)
@pytest.mark.parametrize("include_message", [False, True])
@pytest.mark.parametrize("transport_loss", [False, True])
async def test_lookup_privacy_does_not_hide_unrelated_concurrent_http(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    include_message: bool,
    transport_loss: bool,
) -> None:
    """Suppress sensitive wire records and keep unrelated logs and safe results."""
    caplog.set_level(logging.DEBUG)
    private_started = asyncio.Event()
    unrelated_done = asyncio.Event()
    unrelated = respx_router.get(UNRELATED).respond(200)

    async def other_traffic() -> None:
        """Emit ordinary HTTP records while the private request is active."""
        await private_started.wait()
        try:
            await mock_httpx_client.get(UNRELATED)
        finally:
            unrelated_done.set()

    async def respond(request: httpx.Request) -> httpx.Response:
        """Inject raw protocol and response fields or a nested transport cause."""
        logging.getLogger("httpcore2.http11").debug(
            "%s %s %s", request.url, request.headers["Authorization"], PRIVATE
        )
        private_started.set()
        async with asyncio.timeout(2):
            await unrelated_done.wait()
        if transport_loss:
            raise httpx.ReadTimeout(PRIVATE, request=request) from RuntimeError(PRIVATE)
        return httpx.Response(
            200,
            json={"data": [ROW | {"message": PRIVATE, "unknown": PRIVATE}]},
            headers={"X-Hospitable-Trace": PRIVATE},
        )

    route = respx_router.get(READ_URL).mock(side_effect=respond)
    client = HospitableApiClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(other_traffic())
        if transport_loss:
            with pytest.raises(HospitableConnectionError) as caught:
                await client.get_scheduled_messages(
                    UUID, include_message=include_message
                )
        else:
            (row,) = await client.get_scheduled_messages(
                UUID, include_message=include_message
            )
    if transport_loss:
        _assert_private(caught.value, caplog)
    else:
        assert row.message == (PRIVATE if include_message else None)
        assert PRIVATE not in repr(row)
    assert client.last_trace_id is None
    for value in (PRIVATE, UUID, synthetic_token):
        assert value not in caplog.text
    assert UNRELATED in caplog.text
    assert len(respx_router.calls) == 2
    assert route.call_count == unrelated.call_count == 1
