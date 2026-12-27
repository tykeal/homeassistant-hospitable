# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify complete body-aware schedule reads at the mocked wire boundary."""

import json
from collections.abc import Callable
from fractions import Fraction

import httpx2 as httpx
import pytest
import respx

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.client import HospitableApiClient
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.exceptions import (
    HospitableConnectionError,
    HospitableError,
    HospitableNotFoundError,
    HospitableResponseError,
)
from custom_components.hospitable.api.scheduled_messages import (
    ScheduledMessage,
    ScheduleExecutor,
)
from custom_components.hospitable.api.write_client import HospitableWriteClient

UUID = "01457f95-cb44-40b0-8203-f4aad048ce1b"
ENDPOINT = "/reservations/{uuid}/scheduled-messages"
URL = BASE_URL + ENDPOINT.format(uuid=UUID)
NEXT = "https://example.invalid/never-follow"
TEXT = "  synthetic marker body\n"
ROW = {
    "id": " opaque-ID:01 ",
    "scheduled_for": "2030-01-01T11:00:00.00000001+05:30",
    "timezone": "UTC",
    "failed": False,
    "message": TEXT,
}


async def _read(
    http: httpx.AsyncClient,
    token: str,
    private: bool,
    executor: ScheduleExecutor | None = None,
) -> tuple[ScheduledMessage, ...]:
    """Read the same scope via standalone lookup or private preflight."""
    provider = StaticTokenProvider(token)
    if private:
        writer = HospitableWriteClient(provider, http, schedule_executor=executor)
        return await writer.get_schedule_for_update(
            UUID,
            include_message=True,  # type: ignore[call-arg]
        )
    reader = HospitableApiClient(provider, http, schedule_executor=executor)
    return await reader.get_scheduled_messages(
        UUID,
        include_message=True,  # type: ignore[call-arg]
    )


@pytest.mark.xfail(
    raises=TypeError,
    reason="T003 / spec 007 FR-002, FR-006: body-aware read mode is missing",
    strict=True,
)
@pytest.mark.parametrize("private", [False, True], ids=["lookup", "preflight"])
async def test_body_aware_read_uses_scoped_executor(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    private: bool,
) -> None:
    """Decode every typed row via the executor without making an extra request."""
    route = respx_router.get(URL).respond(
        200,
        json={
            "data": [
                ROW,
                ROW
                | {
                    "failed": True,
                    "message": None,
                    "scheduled_for": "2030-01-01T05:30:00Z",
                },
            ],
            "links": {"next": None},
            "meta": {"current_page": 1, "last_page": 1, "total": 2},
        },
    )
    decoded: list[httpx.Response] = []

    async def executor[T](
        decode: Callable[[httpx.Response], T], response: httpx.Response
    ) -> T:
        """Record that body-aware decoding passed through this executor."""
        decoded.append(response)
        return decode(response)

    first, terminal = await _read(mock_httpx_client, synthetic_token, private, executor)
    assert len(decoded) == 1
    assert first.id == terminal.id == ROW["id"]
    assert terminal.failed
    assert first.message == TEXT  # type: ignore[attr-defined]
    assert terminal.message is None  # type: ignore[attr-defined]
    if private:
        original = first.exact_scheduled_for  # type: ignore[attr-defined]
        whole = terminal.exact_scheduled_for  # type: ignore[attr-defined]
        assert original is not None and whole is not None
        assert original - whole == Fraction(1, 100_000_000)
    assert TEXT.strip() not in repr((first, terminal))
    assert len(respx_router.calls) == route.call_count == 1
    request = route.calls.last.request
    assert request.method == "GET"
    assert str(request.url) == URL
    assert request.headers["Authorization"] == f"Bearer {synthetic_token}"


@pytest.mark.xfail(
    raises=TypeError,
    reason="T003 / spec 007 FR-002, FR-006: body-aware read mode is missing",
    strict=True,
)
@pytest.mark.parametrize("private", [False, True], ids=["lookup", "preflight"])
@pytest.mark.parametrize(
    ("status", "payload", "headers", "error"),
    [
        (200, None, {}, HospitableResponseError),
        (200, [], {}, HospitableResponseError),
        (200, {"data": {}}, {}, HospitableResponseError),
        (201, {"data": []}, {}, HospitableResponseError),
        (206, {"data": [ROW]}, {}, HospitableResponseError),
        (302, {"data": [ROW]}, {"Location": NEXT}, HospitableConnectionError),
        (404, {"data": []}, {}, HospitableNotFoundError),
        (503, {"data": []}, {}, HospitableConnectionError),
        (
            200,
            {"data": [ROW]},
            {"Content-Range": "items 0-0/2"},
            HospitableResponseError,
        ),
        (
            200,
            {"data": [ROW]},
            {"Link": f'<{NEXT}>; rel="next"'},
            HospitableResponseError,
        ),
        (200, {"data": [ROW], "links": {"next": NEXT}}, {}, HospitableResponseError),
        (200, {"data": [ROW], "truncated": True}, {}, HospitableResponseError),
        (
            200,
            {"data": [ROW], "meta": {"current_page": 2}},
            {},
            HospitableResponseError,
        ),
        (200, {"data": [ROW], "pagination": {"total": 2}}, {}, HospitableResponseError),
        (
            200,
            {"data": [ROW], "pagination": {"last_page": True}},
            {},
            HospitableResponseError,
        ),
        (
            200,
            {"data": [ROW, ROW | {"failed": True, "timezone": "not-an-IANA-zone"}]},
            {},
            HospitableResponseError,
        ),
    ],
)
async def test_body_aware_read_fails_closed(
    respx_router: respx.Router,
    synthetic_token: str,
    private: bool,
    status: int,
    payload: object,
    headers: dict[str, str],
    error: type[HospitableError],
) -> None:
    """Reject partial and malformed evidence even with client redirect following."""
    route = respx_router.get(URL)
    if payload is None:
        route.respond(status, content="not JSON", headers=headers)
    else:
        route.respond(status, json=payload, headers=headers)
    if private and error is HospitableConnectionError:
        error = HospitableResponseError
    async with httpx.AsyncClient(follow_redirects=True) as http:
        with pytest.raises(error) as caught:
            await _read(http, synthetic_token, private)
    assert caught.value.endpoint == ENDPOINT
    assert caught.value.status == status
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert len(respx_router.calls) == route.call_count == 1
    assert route.calls.last.request.headers["Authorization"] == (
        f"Bearer {synthetic_token}"
    )


@pytest.mark.xfail(
    raises=TypeError,
    reason="T003 / spec 007 FR-002, FR-006: distinct read modes are missing",
    strict=True,
)
@pytest.mark.parametrize("private", [False, True], ids=["lookup", "preflight"])
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"data": [ROW], "truncated": 0}, id="truncation-flag"),
        pytest.param({"data": [ROW], "meta": {"has_more": []}}, id="more-flag"),
        pytest.param({"data": [ROW], "meta": []}, id="metadata-container"),
        pytest.param({"data": [ROW | {"id": " \t"}]}, id="blank-id"),
        pytest.param({"data": [ROW | {"id": "\ud800"}]}, id="non-utf8-id"),
    ],
)
async def test_replacement_evidence_is_stricter_than_standalone_lookup(
    respx_router: respx.Router,
    mock_httpx_client: httpx.AsyncClient,
    synthetic_token: str,
    private: bool,
    payload: dict[str, object],
) -> None:
    """Reject unsafe replacement metadata without changing legacy lookup acceptance."""
    route = respx_router.get(URL).respond(200, content=json.dumps(payload))
    if private:
        with pytest.raises(HospitableResponseError) as caught:
            await _read(mock_httpx_client, synthetic_token, private)
        assert caught.value.endpoint == ENDPOINT
        assert caught.value.status == 200
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
    else:
        (result,) = await _read(mock_httpx_client, synthetic_token, private)
        assert result.message == TEXT  # type: ignore[attr-defined]
    assert len(respx_router.calls) == route.call_count == 1
