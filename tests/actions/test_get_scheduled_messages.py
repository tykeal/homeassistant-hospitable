# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Exercise the response-only scheduled-message action through Home Assistant."""

from __future__ import annotations

import traceback
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, cast
from unittest.mock import patch

import httpx2 as httpx
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.const import CONF_GUEST_CONTACT_DETAILS, DOMAIN
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)

SERVICE = "get_scheduled_messages"
UUID = "01457f95-cb44-40b0-8203-f4aad048ce1b"
URL = f"{BASE_URL}/reservations/{UUID}/scheduled-messages"
TARGET = {"reservation_uuid": UUID}
CUTOFF = "2030-01-01T00:00:00Z"
FUTURE = "2030-01-01T01:00:00Z"
SENTINELS = (
    "schedule-guest@example.invalid",
    "schedule-private-message",
    "schedule-private-extra",
    SYNTHETIC_TOKEN,
)
LoadEntry = Callable[..., Awaitable[MockConfigEntry]]


async def _call(
    hass: HomeAssistant, data: dict[str, Any], *, return_response: bool = True
) -> ServiceResponse | None:
    """Dispatch via the real service bus and distinguish an absent action."""
    assert hass.services.has_service(DOMAIN, SERVICE), f"{SERVICE} is not registered"
    return await hass.services.async_call(
        DOMAIN, SERVICE, data, blocking=True, return_response=return_response
    )


def _row(identifier: str, scheduled_for: str = FUTURE, **state: Any) -> dict[str, Any]:
    """Build a synthetic provider row with optional delivery state."""
    return {
        "id": identifier,
        "scheduled_for": scheduled_for,
        "timezone": "UTC",
        "failed": False,
    } | state


def _schedule_calls(router: respx.Router) -> list[httpx.Request]:
    """Return requests to any reservation's scheduled-message endpoint."""
    return [
        call.request
        for call in router.calls
        if call.request.url.path.endswith("/scheduled-messages")
    ]


def _messages(result: ServiceResponse) -> list[dict[str, str]]:
    """Check the JSON row structure before inspecting the projected keys."""
    assert result is not None
    messages = result["messages"]
    assert isinstance(messages, list)
    for message in messages:
        assert isinstance(message, dict)
        assert all(isinstance(value, str) for value in message.values())
    return cast("list[dict[str, str]]", messages)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No schedule filter (spec 005 FR-001, spec 005 FR-003, spec 005 FR-004)",
    strict=True,
)
async def test_pending_messages_use_one_pre_io_cutoff(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
) -> None:
    """Filter all states, retain ties, sort by instant and reread each call."""
    await loaded_config_entry_factory(hass)
    rows = [
        _row("later", "2030-01-01T02:00:00Z"),
        _row("tied-1", "2030-01-01T06:30:00+05:30", sent_at=None),
        _row("past", "2029-12-31T23:59:59Z"),
        _row(" opaque:first ", "2029-12-31T20:30:00-04:00"),
        _row("cancelled", cancelled_at=CUTOFF),
        _row("tied-2", cancelled_at=None),
        _row("sent", sent_at=CUTOFF),
        _row("failed", failed=True),
        _row("at-cutoff", CUTOFF),
    ]

    def respond(_request: httpx.Request) -> httpx.Response:
        """Advance past all due times during the GET, not before it."""
        freezer.move_to("2030-01-01T03:00:00Z")
        return httpx.Response(200, json={"data": rows})

    route = respx_router.get(URL).mock(side_effect=respond)
    freezer.move_to(CUTOFF)
    result = await _call(hass, TARGET)
    assert result is not None
    messages = _messages(result)
    assert result == {"reservation_uuid": UUID, "found": True, "messages": messages}
    assert len(messages) == 4
    assert messages[0]["id"] == " opaque:first "
    assert messages[-1]["id"] == "later"
    assert {message["id"] for message in messages[1:3]} == {"tied-1", "tied-2"}
    assert [datetime.fromisoformat(msg["scheduled_send_time"]) for msg in messages] == [
        datetime.fromisoformat(value)
        for value in (
            "2030-01-01T00:30:00Z",
            FUTURE,
            FUTURE,
            "2030-01-01T02:00:00Z",
        )
    ]
    assert route.call_count == 1
    assert (
        route.calls.last.request.headers["Authorization"] == f"Bearer {SYNTHETIC_TOKEN}"
    )
    freezer.move_to(CUTOFF)
    assert await _call(hass, TARGET) == result
    rows[:] = [_row("changed")]
    freezer.move_to(CUTOFF)
    changed = await _call(hass, TARGET)
    assert changed is not None
    assert [message["id"] for message in _messages(changed)] == ["changed"]
    assert route.call_count == 3
    assert [str(request.url) for request in _schedule_calls(respx_router)] == [URL] * 3


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No response-only UUID validation (spec 005 FR-001, spec 005 FR-002)",
    strict=True,
)
@pytest.mark.parametrize(
    ("data", "return_response", "match"),
    [
        (TARGET, False, "response"),
        ({}, True, "reservation_uuid"),
        ({"reservation_uuid": "HMEXAMPLE"}, True, "UUID"),
        ({"reservation_uuid": 123}, True, "UUID"),
        ({"entity_id": "sensor.hospitable_reservation"}, True, "reservation_uuid"),
    ],
)
async def test_invalid_dispatch_does_not_reach_transport(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    data: dict[str, Any],
    return_response: bool,
    match: str,
) -> None:
    """Reject unsupported targets and calls without a response request."""
    await loaded_config_entry_factory(hass)
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match=match):
        await _call(hass, data, return_response=return_response)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No scheduled account selection (spec 005 FR-001, spec 005 FR-002)",
    strict=True,
)
async def test_direct_uuid_requires_unambiguous_account(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Refuse an unqualified UUID lookup with two loaded accounts."""
    await loaded_config_entry_factory(hass)
    await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="config_entry_id"):
        await _call(hass, TARGET)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No scheduled empty/missing distinction (spec 005 FR-003, spec 005 FR-005)",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "data", "found"),
    [(200, [], True), (200, [_row("failed", failed=True)], True), (404, [], False)],
)
async def test_missing_or_empty_schedule(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    status: int,
    data: list[dict[str, Any]],
    found: bool,
) -> None:
    """Distinguish an empty found schedule from a selected-account 404."""
    await loaded_config_entry_factory(hass)
    route = respx_router.get(URL).respond(status, json={"data": data})
    assert await _call(hass, TARGET) == {
        "reservation_uuid": UUID,
        "found": found,
        "messages": [],
    }
    assert route.call_count == len(_schedule_calls(respx_router)) == 1


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No safe scheduled action errors (spec 005 FR-005, spec 005 FR-006)",
    strict=True,
)
@pytest.mark.parametrize(
    ("response", "match", "reauth"),
    [
        (httpx.Response(400), "rejected", False),
        (httpx.Response(401), "reauthenticate", True),
        (httpx.Response(403, json={"reason_phrase": "scope missing"}), "scope", False),
        (httpx.Response(403), "access", False),
        (httpx.Response(429, headers={"Retry-After": "120"}), "120 seconds", False),
        (httpx.Response(429), "retry", False),
        (httpx.Response(200, json={"data": ["invalid"]}), "complete schedule", False),
        (httpx.Response(206, json={"data": []}), "complete schedule", False),
        (httpx.Response(503), "try again", False),
        (None, "try again", False),
    ],
)
async def test_failed_lookups_never_return_data(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    response: httpx.Response | None,
    match: str,
    reauth: bool,
) -> None:
    """Surface safe guidance, reauth on 401 alone, and do not replay."""
    entry = await loaded_config_entry_factory(hass)
    route = respx_router.get(URL)
    if response is None:
        route.mock(side_effect=httpx.ReadTimeout(SENTINELS[0]))
    else:
        route.mock(return_value=response)
    with (
        patch.object(ConfigEntry, "async_start_reauth", autospec=True) as start_reauth,
        pytest.raises(HomeAssistantError, match=match) as caught,
    ):
        await _call(hass, TARGET)
    if reauth:
        start_reauth.assert_called_once_with(entry, hass)
    else:
        start_reauth.assert_not_called()
    assert "[redacted]" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert route.call_count == len(_schedule_calls(respx_router)) == 1
    if response is not None and response.status_code == 429:
        with pytest.raises(HomeAssistantError, match="retry"):
            await _call(hass, TARGET)
        assert route.call_count == 1


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No scheduled metadata privacy boundary (spec 005 FR-006, spec 005 FR-007)",
    strict=True,
)
@pytest.mark.parametrize("contact_details", [False, True])
async def test_response_errors_diagnostics_and_state_are_private(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    caplog: pytest.LogCaptureFixture,
    contact_details: bool,
    freezer: Any,
) -> None:
    """Reject all scheduled provider context regardless of contact settings."""
    from custom_components.hospitable.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await loaded_config_entry_factory(
        hass, options={CONF_GUEST_CONTACT_DETAILS: contact_details}
    )
    freezer.move_to(CUTOFF)
    detail = " ".join(SENTINELS)
    route = respx_router.get(URL).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "data": [_row("kept", guest=detail, message=detail, extra=detail)]
                },
            ),
            httpx.Response(400, json={"reason_phrase": detail}),
            httpx.Response(200, content=detail),
        ]
    )
    snapshot = {
        state.entity_id: dict(state.attributes) for state in hass.states.async_all()
    }
    result = await _call(hass, TARGET)
    assert result is not None
    assert set(result) == {"reservation_uuid", "found", "messages"}
    (message,) = _messages(result)
    assert set(message) == {"id", "scheduled_send_time"}
    assert message["id"] == "kept"
    errors: list[str] = []
    for _ in range(2):
        with pytest.raises(HomeAssistantError) as caught:
            await _call(hass, TARGET)
        assert caught.value.__cause__ is None and caught.value.__context__ is None
        errors.extend(traceback.format_exception(caught.value))
    assert "[redacted]" not in "".join(errors)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    state_after = {
        state.entity_id: dict(state.attributes) for state in hass.states.async_all()
    }
    assert state_after == snapshot
    observable = f"{result} {caplog.text} {diagnostics} {state_after} {errors}"
    for sentinel in SENTINELS:
        assert sentinel not in observable
    assert route.call_count == len(_schedule_calls(respx_router)) == 3


@pytest.mark.xfail(
    raises=AssertionError,
    reason="No on-demand scheduled lifecycle (spec 005 FR-002, spec 005 FR-007)",
    strict=True,
)
async def test_no_scheduled_fetch_until_invoked(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Do not fetch schedules during setup, idle, refresh or reload."""
    route = respx_router.get(URL).respond(200, json={"data": []})
    entry = await loaded_config_entry_factory(hass)
    assert not _schedule_calls(respx_router)
    await hass.async_block_till_done()
    assert not _schedule_calls(respx_router)
    await entry.runtime_data["coordinators"]["reservations"].async_refresh()
    assert not _schedule_calls(respx_router)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not _schedule_calls(respx_router)
    before = len(respx_router.calls)
    assert await _call(hass, TARGET) is not None
    assert len(respx_router.calls) == before + 1 == route.call_count + before
    assert set(call.request.method for call in respx_router.calls) == {"GET"}
