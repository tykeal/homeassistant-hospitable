# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify one text-only replacement and exact send-time confirmation."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from typing import Any

import httpx2 as httpx
import pytest
import respx

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.const import BASE_URL, SCHEDULED_MESSAGE_PATH
from custom_components.hospitable.api.exceptions import (
    HospitableError,
    HospitableNotFoundError,
    HospitableRequestValidationError,
    HospitableScheduleAdmissionError,
    HospitableScheduleIndeterminateError,
)
from custom_components.hospitable.api.scheduled_messages import exact_utc_seconds
from custom_components.hospitable.api.write_client import HospitableWriteClient

ID = " é/../%2F?# "
URL = BASE_URL + "/scheduled-messages/%20%C3%A9%2F..%2F%252F%3F%23%20"
TEXT = "  Item: 0007. é\n"
CUTOFF = datetime(2099, 1, 1, tzinfo=UTC)
ORIGINAL = exact_utc_seconds(CUTOFF) + Fraction(1, 100_000_000)
ROW = {
    "id": ID,
    "message": TEXT,
    "scheduled_for": "2099-01-01T00:00:00.00000001Z",
    "timezone": "UTC",
    "failed": False,
}


async def _replace(
    client: HospitableWriteClient,
    *,
    text: str = TEXT,
    original: Fraction = ORIGINAL,
) -> None:
    """Invoke the replacement-only client operation."""
    await client.replace_scheduled_message_text(  # type: ignore[attr-defined]
        ID, text, original_instant=original
    )


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T006 / spec 007 FR-009: replacement-specific PATCH is missing",
    strict=True,
)
@pytest.mark.parametrize(
    "time",
    [
        "2099-01-01T00:00:00.00000001Z",
        "2099-01-01T05:30:00.000000010+05:30",
        "2098-12-31t20:00:00.0000000100-04:00",
    ],
)
async def test_patch_confirms_exact_future_instant_through_opaque_path(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    freezer: Any,
    time: str,
) -> None:
    """Send only final text with a once-encoded ID, and confirm offset equivalence."""
    freezer.move_to(CUTOFF)
    route = respx_router.patch(URL).respond(
        200, json={"data": ROW | {"scheduled_for": time}}
    )
    client = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    await _replace(client)
    assert len(respx_router.calls) == route.call_count == 1
    request = route.calls.last.request
    assert request.method == "PATCH"
    assert str(request.url) == URL
    assert json.loads(request.content) == {"message": TEXT}
    assert request.headers["Authorization"] == f"Bearer {synthetic_token}"
    assert "If-Match" not in request.headers
    assert "If-Unmodified-Since" not in request.headers


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T006 / spec 007 FR-009, FR-010: replacement confirmation is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "data", "error"),
    [
        (200, None, HospitableScheduleIndeterminateError),
        (200, [], HospitableScheduleIndeterminateError),
        (200, {"id": ID}, HospitableScheduleIndeterminateError),
        (200, ROW | {"id": "different"}, HospitableScheduleIndeterminateError),
        (200, ROW | {"message": None}, HospitableScheduleIndeterminateError),
        (200, ROW | {"message": TEXT.strip()}, HospitableScheduleIndeterminateError),
        (200, ROW | {"timezone": "Invalid/Mock"}, HospitableScheduleIndeterminateError),
        (200, ROW | {"failed": 0}, HospitableScheduleIndeterminateError),
        (200, ROW | {"failed": True}, HospitableScheduleIndeterminateError),
        (
            200,
            ROW | {"sent_at": ROW["scheduled_for"]},
            HospitableScheduleIndeterminateError,
        ),
        (
            200,
            ROW | {"cancelled_at": ROW["scheduled_for"]},
            HospitableScheduleIndeterminateError,
        ),
        (
            200,
            ROW | {"scheduled_for": "2099-01-01T00:00:00.00000002Z"},
            HospitableScheduleIndeterminateError,
        ),
        (
            200,
            ROW | {"scheduled_for": "2099-01-01T00:00:00Z"},
            HospitableScheduleIndeterminateError,
        ),
        (
            200,
            ROW | {"scheduled_for": "2099-01-01T00:00:00.00000001"},
            HospitableScheduleIndeterminateError,
        ),
        (202, ROW, HospitableScheduleIndeterminateError),
        (204, None, HospitableScheduleIndeterminateError),
        (307, ROW, HospitableScheduleIndeterminateError),
        (400, ROW, HospitableRequestValidationError),
        (404, ROW, HospitableNotFoundError),
        (503, ROW, HospitableScheduleIndeterminateError),
        (None, None, HospitableScheduleIndeterminateError),
    ],
)
async def test_patch_outcomes_never_retry_follow_or_read_back(
    respx_router: respx.Router,
    synthetic_token: str,
    freezer: Any,
    status: int | None,
    data: object,
    error: type[HospitableError],
) -> None:
    """Require authoritative confirmation; distinguish definite rejections."""
    freezer.move_to(CUTOFF)
    route = respx_router.patch(URL)
    if status is None:
        route.mock(side_effect=httpx.ReadTimeout("synthetic lost reply"))
    else:
        route.respond(
            status,
            json={"data": data},
            headers={"Location": "https://example.invalid/never-follow"},
        )
    async with httpx.AsyncClient(follow_redirects=True) as http:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), http)
        with pytest.raises(error) as caught:
            await _replace(client)
    assert caught.value.status == status
    assert caught.value.endpoint == SCHEDULED_MESSAGE_PATH
    assert caught.value.__cause__ is caught.value.__context__ is None
    assert len(respx_router.calls) == route.call_count == 1


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T006 / spec 007 FR-006, FR-009: exact PATCH admission is missing",
    strict=True,
)
@pytest.mark.parametrize("phase", ["auth", "decode"])
async def test_patch_rechecks_utc_after_auth_and_awaited_decode(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    freezer: Any,
    phase: str,
) -> None:
    """Reject at exact due time before dispatch or classify after dispatch."""
    freezer.move_to(CUTOFF - timedelta(microseconds=1))
    route = respx_router.patch(URL).respond(
        200, json={"data": ROW | {"scheduled_for": "2099-01-01T00:00:00Z"}}
    )
    checkpoints: list[str] = []

    class ClockedProvider:
        """Advance UTC inside the awaited authentication for the dispatch case."""

        async def get_token(self) -> str:
            """Return the synthetic token after the chosen clock change."""
            await asyncio.sleep(0)
            checkpoints.append("auth")
            if phase == "auth":
                freezer.move_to(CUTOFF)
            return synthetic_token

    async def executor[T](
        decode: Callable[[httpx.Response], T], response: httpx.Response
    ) -> T:
        """Decode before advancing UTC, then return the earlier valid evidence."""
        parsed = decode(response)
        await asyncio.sleep(0)
        checkpoints.append("decode")
        freezer.move_to(CUTOFF)
        return parsed

    client = HospitableWriteClient(
        ClockedProvider(), mock_httpx_client, schedule_executor=executor
    )
    if phase == "auth":
        with pytest.raises(HospitableScheduleAdmissionError):
            await _replace(client, original=exact_utc_seconds(CUTOFF))
        assert checkpoints == ["auth"]
        assert len(respx_router.calls) == route.call_count == 0
    else:
        with pytest.raises(HospitableScheduleIndeterminateError):
            await _replace(client, original=exact_utc_seconds(CUTOFF))
        assert checkpoints == ["auth", "decode"]
        assert len(respx_router.calls) == route.call_count == 1


@pytest.mark.xfail(
    raises=AttributeError,
    reason="T006 / spec 007 FR-010: replacement-specific preparation is missing",
    strict=True,
)
async def test_patch_serialization_failure_submits_nothing(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
) -> None:
    """Treat serialization failure as no dispatch, not an uncertain edit."""
    client = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    with pytest.raises(HospitableScheduleAdmissionError) as caught:
        await _replace(client, text="\ud800")
    assert caught.value.status is None
    assert caught.value.__cause__ is caught.value.__context__ is None
    assert not respx_router.calls
