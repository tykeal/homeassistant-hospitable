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
import probatio
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.hospitable.api import scheduled_messages
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.const import (
    CONF_ACCOUNT_NAMESPACE,
    CONF_GUEST_CONTACT_DETAILS,
    DOMAIN,
)
from custom_components.hospitable.entity import build_unique_id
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


@pytest.mark.parametrize(
    ("data", "return_response", "match"),
    [
        (TARGET, False, "response"),
        ({}, True, "reservation_uuid"),
        ({"reservation_uuid": "HMEXAMPLE"}, True, "UUID"),
        ({"reservation_uuid": 123}, True, "UUID"),
        (
            {"entity_id": "sensor.hospitable_reservation"},
            True,
            "registered Hospitable reservation-status sensor",
        ),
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
    monkeypatch: pytest.MonkeyPatch,
    response: httpx.Response | None,
    match: str,
    reauth: bool,
) -> None:
    """Surface safe guidance, reauth on 401 alone, and do not replay."""
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: 100.0)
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


def _reservation_sensor(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Find a real reservation-status sensor registered by entry setup."""
    unique_id = build_unique_id(
        entry.data[CONF_ACCOUNT_NAMESPACE], "prop-example-001", "reservation_status"
    )
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


async def test_loaded_client_decodes_in_home_assistant_executor(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Track scheduled-message decoding as a Home Assistant executor job."""
    route = respx_router.get(URL).respond(200, json={"data": []})
    with patch.object(
        hass, "async_add_executor_job", wraps=hass.async_add_executor_job
    ) as executor:
        await loaded_config_entry_factory(hass)
        executor.reset_mock()
        result = await _call(hass, TARGET)
    assert result == {"reservation_uuid": UUID, "found": True, "messages": []}
    assert route.call_count == 1
    assert any(
        call.args[0] is scheduled_messages._decode for call in executor.call_args_list
    )


async def test_selected_account_uuid_and_sensor_return_same_schedule(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
) -> None:
    """Use only the explicitly selected account for both supported targets."""
    # Establish the time before the entries schedule their coordinator refreshes.
    freezer.move_to(CUTOFF)
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    entity_id = _reservation_sensor(hass, selected)
    hass.states.async_set(entity_id, "active", {"reservation_id": UUID})
    respx_router.get(URL).respond(200, json={"data": [_row("kept")]})
    before = len(respx_router.calls)
    account = {"config_entry_id": selected.entry_id}
    direct = await _call(hass, TARGET | account)
    sensor = await _call(hass, {"entity_id": entity_id} | account)
    assert (
        sensor
        == direct
        == {
            "reservation_uuid": UUID,
            "found": True,
            "messages": [{"id": "kept", "scheduled_send_time": FUTURE}],
        }
    )
    calls = _schedule_calls(respx_router)
    assert len(respx_router.calls) == before + 2
    assert len(calls) == 2
    for request in calls:
        assert request.method == "GET"
        assert str(request.url) == URL
        assert request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_selected_account_status_has_no_fallback(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    status: int,
) -> None:
    """Never replay or consult the other account; reauth only the selected 401."""
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    route = respx_router.get(URL).respond(status)
    before = len(respx_router.calls)
    action_data = TARGET | {"config_entry_id": selected.entry_id}
    with patch.object(ConfigEntry, "async_start_reauth", autospec=True) as start_reauth:
        try:
            result = await _call(hass, action_data)
        except HomeAssistantError as error:
            assert not isinstance(error, ServiceValidationError), (
                "the action must accept an explicitly selected loaded account"
            )
            assert status in {401, 403}
            assert ("reauthenticate" if status == 401 else "access") in str(error)
            assert error.__cause__ is None and error.__context__ is None
        else:
            assert status == 404
            assert result == {"reservation_uuid": UUID, "found": False, "messages": []}
        if status == 401:
            start_reauth.assert_called_once_with(selected, hass)
        else:
            start_reauth.assert_not_called()
    assert len(respx_router.calls) == before + 1
    assert route.call_count == 1
    assert str(route.calls.last.request.url) == URL
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"


@pytest.mark.parametrize("unloaded", [False, True])
async def test_explicit_account_must_be_loaded(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    unloaded: bool,
) -> None:
    """Reject unknown and unloaded entries while the service remains registered."""
    await loaded_config_entry_factory(hass)
    account_id = "unknown-entry"
    if unloaded:
        other = await loaded_config_entry_factory(
            hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
        )
        account_id = other.entry_id
        assert await hass.config_entries.async_unload(account_id)
        await hass.async_block_till_done()
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="No loaded Hospitable account"):
        await _call(hass, TARGET | {"config_entry_id": account_id})
    assert len(respx_router.calls) == before


def _ineligible_sensor(
    hass: HomeAssistant, selected: ConfigEntry, other: ConfigEntry, scenario: str
) -> str:
    """Create an ineligible registry/state combination without touching HTTP."""
    registry = er.async_get(hass)
    if scenario == "other-account":
        entity_id = _reservation_sensor(hass, other)
    elif scenario == "unregistered":
        entity_id = "sensor.unregistered_scheduled_lookup"
    elif scenario in {"task", "wrong-platform", "wrong-domain"}:
        unique_id = build_unique_id(
            selected.data[CONF_ACCOUNT_NAMESPACE],
            "prop-example-001",
            "next_task" if scenario == "task" else "reservation_status",
        )
        entity_id = registry.async_get_or_create(
            "binary_sensor" if scenario == "wrong-domain" else "sensor",
            "template" if scenario == "wrong-platform" else DOMAIN,
            unique_id,
            config_entry=selected,
        ).entity_id
    else:
        entity_id = _reservation_sensor(hass, selected)
    if scenario == "no-state":
        hass.states.async_remove(entity_id)
    else:
        attributes: dict[str, Any] = (
            {}
            if scenario == "no-reservation"
            else {
                "reservation_id": {"number": 123, "code": "HMEXAMPLE"}.get(
                    scenario, UUID
                )
            }
        )
        hass.states.async_set(entity_id, "active", attributes)
    return entity_id


@pytest.mark.parametrize(
    ("scenario", "match"),
    [
        ("both", "exactly one"),
        ("neither", "exactly one"),
        ("other-account", "different Hospitable account"),
        ("wrong-platform", "registered Hospitable reservation-status sensor"),
        ("wrong-domain", "registered Hospitable reservation-status sensor"),
        ("task", "registered Hospitable reservation-status sensor"),
        ("unregistered", "registered Hospitable reservation-status sensor"),
        ("no-state", "currently report a reservation UUID"),
        ("no-reservation", "currently report a reservation UUID"),
        ("number", "currently report a reservation UUID"),
        ("code", "currently report a reservation UUID"),
    ],
)
async def test_bad_sensor_or_conflicting_targets_never_reach_transport(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    scenario: str,
    match: str,
) -> None:
    """A reservation_id attribute alone never authorizes a sensor lookup."""
    other = await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    data = {"config_entry_id": selected.entry_id}
    if scenario != "neither":
        data["entity_id"] = _ineligible_sensor(hass, selected, other, scenario)
    if scenario == "both":
        data.update(TARGET)
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match=match):
        await _call(hass, data)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T010 / spec 007 FR-001, FR-002: include_message is not registered",
    strict=True,
)
async def test_body_opt_in_changes_only_eligible_rows_and_keys(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
) -> None:
    """Keep the legacy snapshot, ties, and exact metadata in all lookup modes."""
    freezer.move_to(CUTOFF)
    await loaded_config_entry_factory(hass)
    text = " \tResolved synthetic text é\n"
    rows = [
        _row(
            "later", "2030-01-01T02:00:00Z", message=None, template="private template"
        ),
        _row("tied-first", "2030-01-01T06:30:00+05:30", message=text),
        _row("past", "2029-12-31T23:59:59Z", message=[]),
        _row("earliest", "2030-01-01T00:30:00Z", template="must not substitute"),
        _row("sent", sent_at=CUTOFF, message={"private": True}),
        _row("tied-second", message=""),
        _row("cancelled", cancelled_at=CUTOFF, message=17),
        _row("failed", failed=True, message=False),
        _row("at-cutoff", CUTOFF, message=17),
    ]

    def respond(_request: httpx.Request) -> httpx.Response:
        """Move the wall clock during I/O; do not change the pre-I/O cutoff."""
        freezer.move_to("2030-01-01T03:00:00Z")
        return httpx.Response(200, json={"data": rows})

    route = respx_router.get(URL).mock(side_effect=respond)
    messages: list[dict[str, str | None]] = [
        {"id": identifier, "scheduled_send_time": time}
        for identifier, time in (
            ("earliest", "2030-01-01T00:30:00Z"),
            ("tied-first", "2030-01-01T06:30:00+05:30"),
            ("tied-second", FUTURE),
            ("later", "2030-01-01T02:00:00Z"),
        )
    ]
    expected = {"reservation_uuid": UUID, "found": True, "messages": messages}
    before = len(respx_router.calls)
    for data in (TARGET, TARGET | {"include_message": False}):
        freezer.move_to(CUTOFF)
        assert await _call(hass, data) == expected
    freezer.move_to(CUTOFF)
    assert await _call(hass, TARGET | {"include_message": True}) == expected | {
        "messages": [
            message | {"message": body}
            for message, body in zip(messages, (None, text, "", None), strict=True)
        ]
    }
    assert len(respx_router.calls) == before + 3
    assert route.call_count == 3
    assert [request.method for request in _schedule_calls(respx_router)] == ["GET"] * 3


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T010 / spec 007 FR-002: eligible-body validation mode is missing",
    strict=True,
)
async def test_malformed_eligible_body_fails_only_opt_in(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
) -> None:
    """Do not use partially valid body data or fail any metadata-only call."""
    freezer.move_to(CUTOFF)
    await loaded_config_entry_factory(hass)
    secret = "synthetic-malformed-body-value"
    rows = [_row("valid", message="synthetic good text"), _row("bad", message=[secret])]
    route = respx_router.get(URL).respond(200, json={"data": rows})
    expected = {
        "reservation_uuid": UUID,
        "found": True,
        "messages": [
            {"id": "valid", "scheduled_send_time": FUTURE},
            {"id": "bad", "scheduled_send_time": FUTURE},
        ],
    }
    assert await _call(hass, TARGET) == expected
    with pytest.raises(HomeAssistantError, match="message body") as error:
        await _call(hass, TARGET | {"include_message": True})
    assert error.value.__cause__ is error.value.__context__ is None
    assert secret not in repr(error.value)
    assert await _call(hass, TARGET | {"include_message": False}) == expected
    assert route.call_count == len(_schedule_calls(respx_router)) == 3


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T010 / spec 007 FR-001: opted-in empty/not-found/error lookup is missing",
    strict=True,
)
@pytest.mark.parametrize("status", [200, 404, 206])
async def test_body_opt_in_keeps_empty_not_found_and_error_distinct(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    status: int,
) -> None:
    """The opt-in does not change how a scoped response status is handled."""
    await loaded_config_entry_factory(hass)
    route = respx_router.get(URL).respond(status, json={"data": []})
    before = len(respx_router.calls)
    data = TARGET | {"include_message": True}
    if status == 206:
        with pytest.raises(HomeAssistantError, match="complete schedule"):
            await _call(hass, data)
    else:
        assert await _call(hass, data) == {
            "reservation_uuid": UUID,
            "found": status == 200,
            "messages": [],
        }
    assert len(respx_router.calls) == before + 1
    assert route.call_count == 1


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T010 / spec 007 FR-001, FR-005: opted-in live sensor targeting is missing",
    strict=True,
)
async def test_body_opt_in_targets_current_sensor_reservation_after_checkout(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
) -> None:
    """Use the sensor's current reservation and the same account as a UUID call."""
    freezer.move_to(CUTOFF)
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    entity = _reservation_sensor(hass, selected)
    previous = "95454467-0057-4ce0-85ad-41eff98f4f86"
    old_url = f"{BASE_URL}/reservations/{previous}/scheduled-messages"
    old = respx_router.get(old_url).respond(200, json={"data": []})
    current = respx_router.get(URL).respond(
        200, json={"data": [_row("current", message="current synthetic text")]}
    )
    account = {"config_entry_id": selected.entry_id}
    hass.states.async_set(entity, "active", {"reservation_id": previous})
    assert await _call(hass, account | {"entity_id": entity}) == {
        "reservation_uuid": previous,
        "found": True,
        "messages": [],
    }
    hass.states.async_set(entity, "active", {"reservation_id": UUID})
    data = account | {"include_message": True}
    assert (
        await _call(hass, data | {"entity_id": entity})
        == await _call(hass, data | TARGET)
        == {
            "reservation_uuid": UUID,
            "found": True,
            "messages": [
                {
                    "id": "current",
                    "scheduled_send_time": FUTURE,
                    "message": "current synthetic text",
                }
            ],
        }
    )
    assert old.call_count == 1 and current.call_count == 2
    for request in _schedule_calls(respx_router):
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T010 / spec 007 FR-001, FR-005: opted-in sensor validation is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("scenario", "match"),
    [
        ("no-reservation", "currently report a reservation UUID"),
        ("unavailable", "currently report a reservation UUID"),
        ("other-account", "different Hospitable account"),
    ],
)
async def test_body_opt_in_never_accepts_invalid_live_sensor_evidence(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    scenario: str,
    match: str,
) -> None:
    """Even a well-formed sensor attribute cannot bypass availability or account."""
    other = await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    entity = _ineligible_sensor(hass, selected, other, scenario)
    if scenario == "unavailable":
        hass.states.async_set(entity, "unavailable", {"reservation_id": UUID})
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match=match):
        await _call(
            hass,
            {
                "entity_id": entity,
                "config_entry_id": selected.entry_id,
                "include_message": True,
            },
        )
    assert len(respx_router.calls) == before
