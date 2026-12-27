# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Wire contract and privacy tests for the scheduled-message GET."""

import traceback
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx2 as httpx
import pytest
import respx

from custom_components.hospitable.api import scheduled_messages
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableConnectionError,
    HospitableError,
    HospitableForbiddenError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableResponseError,
    HospitableScopeError,
)
from custom_components.hospitable.api.scheduled_messages import ScheduledMessage
from custom_components.hospitable.api.write_client import HospitableWriteClient

UUID = "01457f95-cb44-40b0-8203-f4aad048ce1b"
ENDPOINT = "/reservations/{uuid}/scheduled-messages"
URL = BASE_URL + ENDPOINT.format(uuid=UUID)
SENTINELS = ("mock-contact@example.invalid", "mock-message-body", "mock-unknown")
ROW = {
    "id": " opaque-ID:01 ",
    "scheduled_for": "2030-01-01T11:00:00+05:30",
    "timezone": "Asia/Kolkata",
    "failed": False,
}


@pytest.mark.xfail(
    raises=AttributeError,
    reason="TDD red phase: spec 006 FR-007: typed row discards the provider timezone",
    strict=True,
)
async def test_schedule_row_retains_iana_timezone(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
) -> None:
    """Retain validated provider zone privately for time verification."""
    route = respx_router.get(URL).respond(200, json={"data": [ROW]})
    client = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    (message,) = await client.get_scheduled_messages(UUID)
    assert route.call_count == 1
    assert message.timezone == "Asia/Kolkata"  # type: ignore[attr-defined]


@pytest.mark.xfail(
    raises=AttributeError,
    reason="TDD red phase: spec 006 FR-007: one-shot update preflight is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("payload", "headers", "complete"),
    [
        ({"data": [ROW]}, {}, True),
        ({"data": [ROW, {}]}, {}, False),
        ({"data": [ROW], "meta": {"total": 2}}, {}, False),
        (
            {"data": [ROW]},
            {"Link": '<https://example.invalid/next>; rel="next"'},
            False,
        ),
        ({"data": [ROW]}, {"Content-Range": "items 0-0/3"}, False),
    ],
)
async def test_update_preflight_requires_complete_reservation_schedule(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    payload: dict[str, object],
    headers: dict[str, str],
    complete: bool,
) -> None:
    """Never substitute a partial schedule or follow a continuation URL."""
    route = respx_router.get(URL).respond(200, json=payload, headers=headers)
    client = HospitableWriteClient(
        StaticTokenProvider(synthetic_token), mock_httpx_client
    )
    if complete:
        (message,) = await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
        assert message.id == ROW["id"]
    else:
        with pytest.raises(HospitableResponseError):
            await client.get_schedule_for_update(UUID)  # type: ignore[attr-defined]
    assert len(respx_router.calls) == route.call_count == 1
    assert (
        route.calls.last.request.headers["Authorization"] == f"Bearer {synthetic_token}"
    )


def assert_private(
    exc: HospitableError, caplog: pytest.LogCaptureFixture, *extra: str
) -> None:
    """Check that observable failures carry neither provider detail nor a chain."""
    assert exc.__cause__ is None
    assert exc.__context__ is None
    combined = f"{vars(exc)} {exc!r} {traceback.format_exception(exc)} {caplog.text}"
    for sentinel in (*SENTINELS, *extra):
        assert sentinel not in combined


@pytest.mark.parametrize("empty", [False, True])
async def test_wire_and_typed_metadata(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    api_client_factory: Callable[..., Any],
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    empty: bool,
) -> None:
    """Read the complete array via one authenticated GET and keep only metadata."""
    rows = [
        ROW
        | dict(zip(("guest", "message", "unknown"), SENTINELS, strict=True))
        | {"reservation_code": synthetic_token},
        ROW
        | {
            "id": "second",
            "scheduled_for": "2030-01-01T06:30:00Z",
            "sent_at": None,
            "cancelled_at": "2030-01-01T06:00:00Z",
            "failed": True,
        },
    ]
    route = respx_router.get(URL).respond(200, json={"data": [] if empty else rows})
    client = api_client_factory(mock_httpx_client, synthetic_token)
    result = await client.get_scheduled_messages(UUID)
    assert isinstance(result, tuple)
    if empty:
        assert result == ()
    else:
        first, second = result
        assert isinstance(first, ScheduledMessage)
        assert first.id == ROW["id"]
        assert first.scheduled_for.utcoffset() == timedelta(hours=5, minutes=30)
        assert first.sent_at is None and first.cancelled_at is None
        assert first.failed is False
        assert second.scheduled_for.utcoffset() == timedelta(0)
        assert second.sent_at is None and second.cancelled_at is not None
        assert second.failed is True
        assert not hasattr(first, "timezone")
    assert len(respx_router.calls) == route.call_count == 1
    request = route.calls.last.request
    assert request.method == "GET"
    assert str(request.url) == URL
    assert request.headers["Authorization"] == f"Bearer {synthetic_token}"
    for sentinel in (*SENTINELS, synthetic_token):
        assert sentinel not in repr(result) + caplog.text


@pytest.mark.parametrize(
    ("status", "payload", "headers"),
    [
        (200, None, {}),
        (200, [], {}),
        (200, {}, {}),
        (200, {"data": {}}, {}),
        (200, {"data": ["row"]}, {}),
        (200, {"data": [ROW | {"id": ""}]}, {}),
        (200, {"data": [ROW | {"id": 1}]}, {}),
        (200, {"data": [{k: v for k, v in ROW.items() if k != "failed"}]}, {}),
        (200, {"data": [{k: v for k, v in ROW.items() if k != "timezone"}]}, {}),
        (200, {"data": [{k: v for k, v in ROW.items() if k != "scheduled_for"}]}, {}),
        (200, {"data": [ROW | {"failed": 0}]}, {}),
        (200, {"data": [ROW | {"timezone": 3600}]}, {}),
        (200, {"data": [ROW | {"timezone": "../UTC"}]}, {}),
        (200, {"data": [ROW | {"scheduled_for": "2030-01-01T00:00:00"}]}, {}),
        (200, {"data": [ROW | {"scheduled_for": "2030-02-30T00:00:00Z"}]}, {}),
        (200, {"data": [ROW | {"scheduled_for": "2030-01-01T24:00:00Z"}]}, {}),
        (200, {"data": [ROW | {"scheduled_for": "2030-01-01T00:00:00+01:60"}]}, {}),
        (200, {"data": [ROW | {"sent_at": 1}]}, {}),
        (
            200,
            {"data": [ROW, ROW | {"failed": True, "cancelled_at": SENTINELS[0]}]},
            {},
        ),
        (200, {"data": [], "truncated": True}, {}),
        (200, {"data": [], "links": {"next": "https://example.invalid/next"}}, {}),
        (200, {"data": [], "meta": {"total": 1}}, {}),
        (200, {"data": [ROW], "meta": {"current_page": 2, "last_page": 2}}, {}),
        (200, {"data": [ROW], "pagination": {"total": "2"}}, {}),
        (200, {"data": [ROW], "meta": {"current_page": 1.0}}, {}),
        (200, {"data": [ROW], "meta": {"last_page": True}}, {}),
        (200, {"data": [ROW], "meta": {"total": 0}}, {}),
        (200, {"data": []}, {"Link": '<https://example.invalid/next>; rel="next"'}),
        (200, {"data": []}, {"Content-Range": "items 0-0/3"}),
        (201, {"data": []}, {}),
        (204, {"data": []}, {}),
        (206, {"data": [ROW]}, {}),
    ],
)
async def test_malformed_or_partial(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    api_client_factory: Callable[..., Any],
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    status: int,
    payload: Any,
    headers: dict[str, str],
) -> None:
    """Malformed and partial responses fail safely rather than producing data."""
    route = respx_router.get(URL)
    headers = headers | {"x-hospitable-trace": synthetic_token}
    if payload is None:
        route.respond(
            status, content=" ".join((*SENTINELS, synthetic_token)), headers=headers
        )
    else:
        route.respond(status, json=payload, headers=headers)
    client = api_client_factory(mock_httpx_client, synthetic_token)
    with pytest.raises(HospitableResponseError) as caught:
        await client.get_scheduled_messages(UUID)
    assert caught.value.endpoint == ENDPOINT
    assert caught.value.status == status
    assert caught.value.body == "[redacted]"
    assert_private(caught.value, caplog, synthetic_token)
    assert len(respx_router.calls) == route.call_count == 1


@pytest.mark.parametrize(
    ("status", "reason", "error"),
    [
        (400, "validation", HospitableRequestValidationError),
        (401, "unauthorized", HospitableAuthError),
        (403, "scope missing", HospitableScopeError),
        (403, "not permitted", HospitableForbiddenError),
        (404, "not found", HospitableNotFoundError),
        (429, "rate limit", HospitableRateLimitError),
        (503, "unavailable", HospitableConnectionError),
        (None, "timeout", HospitableConnectionError),
    ],
)
async def test_safe_typed_failures(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    api_client_factory: Callable[..., Any],
    synthetic_token: str,
    caplog: pytest.LogCaptureFixture,
    status: int | None,
    reason: str,
    error: type[HospitableError],
) -> None:
    """Classify failures without exposing raw body, headers or transport errors."""
    detail = " ".join((*SENTINELS, synthetic_token))
    route = respx_router.get(URL)
    if status is None:
        route.mock(side_effect=httpx.ReadTimeout(detail))
    else:
        route.respond(
            status,
            json={"reason_phrase": f"{reason} {detail}", "errors": {"field": [detail]}},
            headers={"x-hospitable-trace": detail},
        )
    client = api_client_factory(mock_httpx_client, synthetic_token)
    with pytest.raises(error) as caught:
        await client.get_scheduled_messages(UUID)
    assert caught.value.endpoint == ENDPOINT
    assert caught.value.status == status
    assert caught.value.body == ("" if status is None else "[redacted]")
    assert_private(caught.value, caplog, synthetic_token)
    assert len(respx_router.calls) == route.call_count == 1


@pytest.mark.parametrize(
    "header",
    ["1800", "Tue, 01 Jan 2030 00:30:00 GMT", "Tue Jan  1 00:30:00 2030"],
)
async def test_authoritative_cooldown(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    api_client_factory: Callable[..., Any],
    synthetic_token: str,
    monkeypatch: pytest.MonkeyPatch,
    header: str,
) -> None:
    """Honor seconds and HTTP-date Retry-After without capping the delay."""
    clock = 100.0
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: clock)
    monkeypatch.setattr(scheduled_messages, "utc_timestamp", lambda: 1893456000.0)
    route = respx_router.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": header}),
            httpx.Response(200, json={"data": []}),
            httpx.Response(200, json={"data": []}),
        ]
    )
    client = api_client_factory(mock_httpx_client, synthetic_token)
    other = api_client_factory(mock_httpx_client, "mock-second-account")
    with pytest.raises(HospitableRateLimitError) as caught:
        await client.get_scheduled_messages(UUID)
    assert caught.value.retry_after == 1800
    clock += 1799
    with pytest.raises(HospitableRateLimitError) as local:
        await client.get_scheduled_messages(UUID)
    assert local.value.retry_after == 1
    assert route.call_count == 1
    assert await other.get_scheduled_messages(UUID) == ()
    assert (
        route.calls.last.request.headers["Authorization"]
        == "Bearer mock-second-account"
    )
    clock += 1
    assert await client.get_scheduled_messages(UUID) == ()
    assert len(respx_router.calls) == route.call_count == 3


@pytest.mark.parametrize("lookup_status", [200, 404])
async def test_fallback_cooldown(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    api_client_factory: Callable[..., Any],
    synthetic_token: str,
    monkeypatch: pytest.MonkeyPatch,
    lookup_status: int,
) -> None:
    """Fall back on missing or malformed hints and clear escalation on success."""
    clock = 100.0
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: clock)
    monkeypatch.setattr(scheduled_messages, "uniform", lambda low, high: high)
    route = respx_router.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers=headers)
            for headers in ({}, {"Retry-After": "-5"}, {"Retry-After": SENTINELS[2]})
        ]
        + [httpx.Response(429) for _ in range(12)]
        + [httpx.Response(lookup_status, json={"data": []}), httpx.Response(429)]
    )
    client = api_client_factory(mock_httpx_client, synthetic_token)
    waits: list[float] = []
    for attempt in range(15):
        with pytest.raises(HospitableRateLimitError) as caught:
            await client.get_scheduled_messages(UUID)
        delay = caught.value.retry_after
        assert delay is not None and 0 < delay <= 300
        waits.append(delay)
        with pytest.raises(HospitableRateLimitError):
            await client.get_scheduled_messages(UUID)
        assert route.call_count == attempt + 1
        clock += delay
    assert waits[0] < waits[1] < waits[2]
    assert waits[-1] == waits[-2] == 300
    if lookup_status == 404:
        with pytest.raises(HospitableNotFoundError):
            await client.get_scheduled_messages(UUID)
    else:
        assert await client.get_scheduled_messages(UUID) == ()
    with pytest.raises(HospitableRateLimitError) as reset:
        await client.get_scheduled_messages(UUID)
    assert reset.value.retry_after == waits[0]
    assert len(respx_router.calls) == route.call_count == 17
