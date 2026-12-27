# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Test transient account-local admission for user-invoked schedule updates."""

import asyncio
from datetime import UTC, datetime
from email.utils import format_datetime
from math import ceil

import httpx2 as httpx
import pytest

from custom_components.hospitable.api import scheduled_messages
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.exceptions import HospitableRateLimitError
from custom_components.hospitable.api.write_client import HospitableWriteClient
from tests.api.test_scheduled_message_updates import PATCH_PATH, PENDING, TEXT
from tests.api.test_scheduled_messages import ROW, UUID

WALL = 1_800_000_000


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Fix wall time and let tests advance monotonic time independently."""
    instant = [100.0]
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: instant[0])
    monkeypatch.setattr(scheduled_messages, "utc_timestamp", lambda: WALL)
    monkeypatch.setattr(scheduled_messages, "uniform", lambda low, high: low)
    return instant


@pytest.mark.xfail(
    raises=ImportError,
    reason="TDD red phase: spec 006 FR-009: schedule cooldown is not reusable",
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
        ({"Retry-After": "9" * 400, "X-RateLimit-Reset": "inf"}, 0.25),
        ({"Retry-After": "-2", "X-RateLimit-Reset": str(WALL - 1)}, 0.25),
        ({"X-RateLimit-Reset": "nan", "RateLimit-Reset": "10"}, 0.25),
        (
            {
                "Retry-After": format_datetime(
                    datetime.fromtimestamp(WALL - 1, UTC), usegmt=True
                )
            },
            0.25,
        ),
        ({"Retry-After": "0", "X-RateLimit-Reset": str(WALL + 20)}, 0.0),
    ],
)
def test_header_precedence_and_expiry(
    clock: list[float], headers: dict[str, str], wait: float
) -> None:
    """Prefer valid Retry-After, then valid epoch reset, then bounded jitter."""
    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleCooldown,
    )

    cooldown = ScheduleCooldown()
    error = cooldown.throttle(httpx.Response(429, headers=headers), PATCH_PATH)
    assert error.retry_after == wait
    if wait:
        with pytest.raises(HospitableRateLimitError) as blocked:
            cooldown.admit(PATCH_PATH)
        assert blocked.value.retry_after is not None
        assert ceil(blocked.value.retry_after) == ceil(wait)
    clock[0] += wait
    cooldown.admit(PATCH_PATH)


@pytest.mark.xfail(
    raises=ImportError,
    reason="TDD red phase: spec 006 FR-009: deadline and fallback streak are missing",
    strict=True,
)
def test_fallback_is_bounded_and_does_not_shorten_deadline(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep monotonic deadlines and jitter in the upper half of the window."""
    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleCooldown,
    )

    windows: list[tuple[float, float]] = []

    def upper(low: float, high: float) -> float:
        """Record the full jitter range and use its upper bound."""
        windows.append((low, high))
        return high

    monkeypatch.setattr(scheduled_messages, "uniform", upper)
    cooldown = ScheduleCooldown()
    long = httpx.Response(429, headers={"Retry-After": "75"})
    assert cooldown.throttle(long, PATCH_PATH).retry_after == 75
    clock[0] += 1
    rate_limited = httpx.Response(429)
    assert cooldown.throttle(rate_limited, PATCH_PATH).retry_after == 74
    for _ in range(15):
        clock[0] += 301
        cooldown.admit(PATCH_PATH)
        error = cooldown.throttle(rate_limited, PATCH_PATH)
        assert error.retry_after is not None and error.retry_after <= 300
    assert windows[:3] == [(0.25, 0.5), (0.5, 1), (1, 2)]
    assert windows[-1] == (150, 300)
    cooldown.complete()
    clock[0] += 301
    assert cooldown.throttle(rate_limited, PATCH_PATH).retry_after == 0.5


@pytest.mark.xfail(
    raises=AttributeError,
    reason="TDD red phase: spec 006 FR-009: GET/PATCH do not share update admission",
    strict=True,
)
@pytest.mark.parametrize("throttle_leg", ["GET", "PATCH"])
async def test_both_legs_share_cooldown_but_other_account_is_isolated(
    clock: list[float], synthetic_token: str, throttle_leg: str
) -> None:
    """Block both verbs locally and retain a streak across successful preflight."""
    calls: list[tuple[str, str]] = []
    throttle = True

    def respond(request: httpx.Request) -> httpx.Response:
        """Throttle only the selected account and operation leg."""
        calls.append((request.method, request.headers["Authorization"]))
        if (
            throttle
            and request.headers["Authorization"] == f"Bearer {synthetic_token}"
            and request.method == throttle_leg
        ):
            return httpx.Response(429)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [ROW]})
        return httpx.Response(200, json={"data": PENDING | {"message": TEXT}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        other = HospitableWriteClient(StaticTokenProvider("mock-other-token"), session)
        with pytest.raises(HospitableRateLimitError) as first:
            if throttle_leg == "GET":
                await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
            else:
                await client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        assert first.value.retry_after == 0.25
        with pytest.raises(HospitableRateLimitError):
            await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
        with pytest.raises(HospitableRateLimitError):
            await client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        assert len(calls) == 1
        await other.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        assert len(calls) == 2
        clock[0] += 1
        throttle = False
        await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
        throttle = True
        with pytest.raises(HospitableRateLimitError) as second:
            if throttle_leg == "GET":
                await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
            else:
                await client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        assert second.value.retry_after == 0.5
        assert len(calls) == 4
        clock[0] += 1
        throttle = False
        await client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        throttle = True
        with pytest.raises(HospitableRateLimitError) as third:
            if throttle_leg == "GET":
                await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
            else:
                await client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        assert third.value.retry_after == 0.25
    assert len(calls) == 6


@pytest.mark.xfail(
    raises=ImportError,
    reason="TDD red phase: spec 006 FR-011: transport re-admission is missing",
    strict=True,
)
@pytest.mark.parametrize("leg", ["GET", "PATCH"])
async def test_cooldown_during_token_await_prevents_dispatch(
    synthetic_token: str, leg: str
) -> None:
    """Recheck admission after an await that makes the deadline stale."""
    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleCooldown,
    )

    cooldown = ScheduleCooldown()
    entered = asyncio.Event()
    release = asyncio.Event()

    class PausedTokenProvider:
        """Suspend authentication until the test installs a cooldown."""

        async def get_token(self) -> str:
            """Tell the test that authentication is pending."""
            entered.set()
            await release.wait()
            return synthetic_token

    def unexpected(_request: httpx.Request) -> httpx.Response:
        """Fail immediately if an inadmissible request gets to transport."""
        pytest.fail("No HTTP call allowed after the deadline is installed")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as session:
        client = HospitableWriteClient(
            PausedTokenProvider(),
            session,
            schedule_cooldown=cooldown,  # type: ignore[call-arg]
        )
        call = (
            client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
            if leg == "GET"
            else client.edit_scheduled_message(PENDING["id"], TEXT)  # type: ignore[attr-defined]
        )
        task = asyncio.create_task(call)
        try:
            async with asyncio.timeout(2):
                await entered.wait()
            cooldown.throttle(
                httpx.Response(429, headers={"Retry-After": "30"}), PATCH_PATH
            )
        finally:
            release.set()
        with pytest.raises(HospitableRateLimitError):
            await task
