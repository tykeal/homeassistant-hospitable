# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Check verified reservation-local minutes, fold handling and expiry races."""

import asyncio
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

import httpx2 as httpx
import pytest
import respx
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.actions import scheduled_message_time
from custom_components.hospitable.api import schedule_transport, scheduled_messages
from custom_components.hospitable.api.auth import TokenProvider, build_auth_headers
from tests.actions.test_edit_scheduled_message import (
    EDIT_DATA,
    PENDING,
    UPDATE_URL,
    call_update,
    require_action,
)
from tests.actions.test_get_scheduled_messages import URL, LoadEntry
from tests.actions.test_reschedule_scheduled_message import RESCHEDULE, TIME_DATA
from tests.actions.test_scheduled_message_update_lifecycle import schedule_calls


@pytest.mark.parametrize(
    "minute",
    [
        None,
        123,
        " 2030-01-01 10:00",
        "2030-01-01 10:00 ",
        "2030-01-01 10:00\n",
        "\uff12\uff10\uff13\uff10-01-01 10:00",
        "2030-1-01 10:00",
        "2030-01-01T10:00",
        "2030-01-01 10:00:00",
        "2030-01-01 10:00-05:00",
        "2030-02-29 10:00",
        "2030-01-01 24:00",
        "2030-01-01 10:60",
        "0000-01-01 10:30",
    ],
)
async def test_bad_local_minute_is_rejected_before_get(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    minute: str | int | None,
) -> None:
    """Require an ASCII full-match real calendar minute before transport."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    with pytest.raises(ServiceValidationError, match="No update submitted"):
        await call_update(
            hass, TIME_DATA | {"new_send_time": minute}, service=RESCHEDULE
        )
    assert not schedule_calls(respx_router)


@pytest.mark.parametrize(
    ("changes", "minute", "guidance"),
    [
        (
            {"timezone": "UTC", "scheduled_for": "2099-01-15T11:00:00Z"},
            "2030-07-01 10:00",
            "time zone",
        ),
        ({"timezone": None}, "2030-07-01 10:00", "complete schedule"),
        ({"timezone": "Invalid/Mock"}, "2030-07-01 10:00", "complete schedule"),
        (
            {"scheduled_for": "2099-01-15T11:00:00-04:00"},
            "2030-07-01 10:00",
            "time zone",
        ),
        ({}, "2030-03-10 02:30", "skipped"),
        ({}, "2030-11-03 01:30", "repeated"),
        ({}, "9999-12-31 23:59", "unambiguous"),
        ({}, "2029-12-31 19:00", "future"),
        ({}, "2029-12-31 18:59", "future"),
    ],
)
async def test_unverified_zone_or_invalid_instant_never_patches(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
    changes: dict[str, object],
    minute: str,
    guidance: str,
) -> None:
    """Do not guess from the HA zone, a fallback UTC, or a previous offset."""
    await hass.config.async_set_time_zone("America/Los_Angeles")
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    freezer.move_to("2030-01-01T00:00:00Z")
    respx_router.get(URL).respond(200, json={"data": [PENDING | changes]})
    with pytest.raises(
        HomeAssistantError, match=rf"(?is)no update submitted.*{guidance}"
    ):
        await call_update(
            hass, TIME_DATA | {"new_send_time": minute}, service=RESCHEDULE
        )
    assert [method for method, _ in schedule_calls(respx_router)] == ["GET"]


async def test_verified_zero_offset_iana_key_is_not_literal_utc_fallback(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Accept independently verified zero-offset zone metadata."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    row = PENDING | {"timezone": "Etc/UTC", "scheduled_for": "2099-01-15T11:00:00Z"}
    respx_router.get(URL).respond(200, json={"data": [row]})
    respx_router.patch(UPDATE_URL).respond(
        200, json={"data": row | {"scheduled_for": "2099-07-01T15:30:00Z"}}
    )
    assert await call_update(hass, TIME_DATA, service=RESCHEDULE) is None
    assert [method for method, _ in schedule_calls(respx_router)] == ["GET", "PATCH"]


async def test_zone_unavailable_after_decode_never_patches(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """An IANA key in the decoded row is not proof its rules can be loaded."""
    await loaded_config_entry_factory(hass)
    respx_router.get(URL).respond(200, json={"data": [PENDING]})
    with (
        patch.object(
            scheduled_message_time,
            "ZoneInfo",
            side_effect=ZoneInfoNotFoundError("mock missing zone rules"),
        ),
        pytest.raises(ServiceValidationError, match=r"No update submitted.*time zone"),
    ):
        await call_update(hass, TIME_DATA, service=RESCHEDULE)
    assert [method for method, _ in schedule_calls(respx_router)] == ["GET"]


@pytest.mark.parametrize("due", ["original", "requested"])
@pytest.mark.parametrize("during", ["preflight", "token"])
async def test_instants_expiring_during_await_do_not_patch(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    freezer: Any,
    due: str,
    during: str,
) -> None:
    """Use fresh strictly-future comparisons after both awaited boundaries."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    freezer.move_to("2030-01-01T05:40:00Z")
    original = (
        "2030-01-01T01:00:00-05:00" if due == "original" else PENDING["scheduled_for"]
    )
    requested = "2030-01-01 01:00" if due == "requested" else TIME_DATA["new_send_time"]
    token_calls = 0

    def schedule(_request: httpx.Request) -> httpx.Response:
        """Return current evidence but let one instant become due during the read."""
        if during == "preflight":
            freezer.move_to("2030-01-01T06:00:00Z")
        return httpx.Response(
            200, json={"data": [PENDING | {"scheduled_for": original}]}
        )

    async def auth(provider: TokenProvider) -> dict[str, str]:
        """Advance time during the action's final auth await, not coordinator auth."""
        nonlocal token_calls
        token_calls += 1
        if token_calls == 2 and during == "token":
            await asyncio.sleep(0)
            freezer.move_to("2030-01-01T06:00:00Z")
        return await build_auth_headers(provider)

    respx_router.get(URL).mock(side_effect=schedule)
    with (
        patch.object(schedule_transport, "build_auth_headers", auth),
        pytest.raises(HomeAssistantError, match="No update submitted"),
    ):
        await call_update(
            hass, TIME_DATA | {"new_send_time": requested}, service=RESCHEDULE
        )
    assert token_calls == (2 if during == "token" else 1)
    assert [method for method, _ in schedule_calls(respx_router)] == ["GET"]


async def test_edit_throttle_during_reschedule_preflight_blocks_second_leg(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """New entry cooldown between read and write must preclude dispatch."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: 100.0)
    seen_get = asyncio.Event()
    release = asyncio.Event()

    async def pause_get(_request: httpx.Request) -> httpx.Response:
        """Hold the preflight while another user action receives a 429."""
        seen_get.set()
        await release.wait()
        return httpx.Response(200, json={"data": [PENDING]})

    preflight = respx_router.get(URL).mock(side_effect=pause_get)
    route = respx_router.patch(UPDATE_URL).respond(429, headers={"Retry-After": "30"})
    moving = asyncio.create_task(call_update(hass, TIME_DATA, service=RESCHEDULE))
    try:
        async with asyncio.timeout(2):
            await seen_get.wait()
        with pytest.raises(HomeAssistantError, match="30 seconds"):
            await call_update(hass, EDIT_DATA)
    finally:
        release.set()
    with pytest.raises(HomeAssistantError, match="No update submitted"):
        await moving
    # The GET callback started before edit; respx records it after the callback
    # returns, so its recorded order is not the dispatch order in this test.
    assert preflight.call_count == route.call_count == 1
    assert len(schedule_calls(respx_router)) == 2
