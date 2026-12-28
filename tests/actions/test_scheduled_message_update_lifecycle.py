# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Check schedule-update account selection and lifetime via the service registry."""

import asyncio
from unittest.mock import patch

import pytest
import respx
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.const import DOMAIN
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_edit_scheduled_message import (
    EDIT,
    EDIT_DATA,
    PENDING,
    TEXT,
    UPDATE_URL,
    call_update,
    require_action,
)
from tests.actions.test_get_scheduled_messages import URL as SCHEDULE_URL
from tests.actions.test_get_scheduled_messages import LoadEntry
from tests.actions.test_placeholder_explicit_replacement import (
    DATA as REPLACEMENT_DATA,
)
from tests.actions.test_placeholder_explicit_replacement import (
    ROW as REPLACEMENT_ROW,
)
from tests.actions.test_placeholder_explicit_replacement import (
    SERVICE as REPLACEMENT,
)
from tests.actions.test_placeholder_explicit_replacement import (
    call_replacement,
    require_replacement,
)


def schedule_calls(router: respx.Router) -> list[tuple[str, str]]:
    """Return only scheduled-message calls, excluding polling traffic."""
    return [
        (call.request.method, call.request.headers["Authorization"])
        for call in router.calls
        if "/scheduled-messages" in call.request.url.path
    ]


async def test_edit_load_select_unload_and_reload(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Never switch accounts or persist a cooldown across the selected load."""
    assert not hass.services.has_service(DOMAIN, EDIT)
    first = await loaded_config_entry_factory(hass)
    require_action(hass)
    assert not schedule_calls(respx_router)
    assert (
        hass.services.async_services_for_domain(DOMAIN)[EDIT].supports_response
        is SupportsResponse.NONE
    )
    route = respx_router.patch(UPDATE_URL).respond(
        200, json={"data": PENDING | {"message": TEXT}}
    )
    assert await call_update(hass, EDIT_DATA) is None
    other = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    assert schedule_calls(respx_router) == [("PATCH", f"Bearer {SYNTHETIC_TOKEN}")]
    with pytest.raises(ServiceValidationError, match="config_entry_id"):
        await call_update(hass, EDIT_DATA)
    with pytest.raises(ServiceValidationError, match="No loaded Hospitable account"):
        await call_update(hass, EDIT_DATA | {"config_entry_id": "mock-unknown-account"})
    chosen = EDIT_DATA | {"config_entry_id": other.entry_id}
    unavailable: dict[str, object] | None
    for unavailable in (None, {}):
        with (
            patch.object(other, "runtime_data", unavailable),
            pytest.raises(ServiceValidationError, match="No update submitted"),
        ):
            await call_update(hass, chosen)
    assert route.call_count == 1
    assert await call_update(hass, chosen) is None
    assert schedule_calls(respx_router)[-1] == ("PATCH", f"Bearer {SECOND_TOKEN}")
    route.respond(429, headers={"Retry-After": "900"})
    with pytest.raises(HomeAssistantError, match="900 seconds"):
        await call_update(hass, chosen)
    assert route.call_count == 3
    assert await hass.config_entries.async_unload(other.entry_id)
    await hass.async_block_till_done()
    require_action(hass)
    with pytest.raises(ServiceValidationError, match="No loaded Hospitable account"):
        await call_update(hass, chosen)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    assert route.call_count == 3
    route.respond(200, json={"data": PENDING | {"message": TEXT}})
    assert await call_update(hass, chosen) is None
    assert await hass.config_entries.async_unload(first.entry_id)
    require_action(hass)
    assert await hass.config_entries.async_unload(other.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, EDIT)
    assert schedule_calls(respx_router) == [
        ("PATCH", f"Bearer {SYNTHETIC_TOKEN}"),
        ("PATCH", f"Bearer {SECOND_TOKEN}"),
        ("PATCH", f"Bearer {SECOND_TOKEN}"),
        ("PATCH", f"Bearer {SECOND_TOKEN}"),
    ]


async def test_edit_rechecks_runtime_after_token_await(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Do not dispatch a request against a load superseded during authentication."""
    entry = await loaded_config_entry_factory(hass)
    require_action(hass)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause(_provider: StaticTokenProvider) -> str:
        """Pause authentication before the final admission check."""
        entered.set()
        await release.wait()
        return SYNTHETIC_TOKEN

    with patch.object(StaticTokenProvider, "get_token", pause):
        action = asyncio.create_task(call_update(hass, EDIT_DATA))
        try:
            async with asyncio.timeout(2):
                await entered.wait()
            # Simulate another load replacing the runtime for this entry.
            with (
                patch.object(entry, "runtime_data", entry.runtime_data.copy()),
                pytest.raises(ServiceValidationError, match="No update submitted"),
            ):
                release.set()
                await action
        finally:
            release.set()
    assert not schedule_calls(respx_router)


async def test_replacement_follows_loaded_accounts_without_unsolicited_schedule_io(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Register only for loaded accounts; setup, idle, reload and unload never read."""
    assert not hass.services.has_service(DOMAIN, REPLACEMENT)
    first = await loaded_config_entry_factory(hass)
    require_replacement(hass)
    assert not schedule_calls(respx_router)
    second = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    assert await hass.config_entries.async_reload(first.entry_id)
    await hass.async_block_till_done()
    require_replacement(hass)
    assert not schedule_calls(respx_router)
    assert await hass.config_entries.async_unload(first.entry_id)
    require_replacement(hass)
    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, REPLACEMENT)
    assert not schedule_calls(respx_router)


async def test_replacement_aborts_in_flight_when_pinned_account_unloads(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """An in-flight explicit action cannot write using an unloaded or other account."""
    entry = await loaded_config_entry_factory(hass)
    await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_replacement(hass)
    get = respx_router.get(SCHEDULE_URL).respond(200, json={"data": [REPLACEMENT_ROW]})
    provider = entry.runtime_data["token_provider"]
    get_token = StaticTokenProvider.get_token
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause(current: StaticTokenProvider) -> str:
        """Pause the pinned runtime after its GET, during PATCH authentication."""
        if current is provider and get.called:
            entered.set()
            await release.wait()
        return await get_token(current)

    with patch.object(StaticTokenProvider, "get_token", pause):
        action = asyncio.create_task(
            call_replacement(
                hass, REPLACEMENT_DATA | {"config_entry_id": entry.entry_id}
            )
        )
        try:
            async with asyncio.timeout(3):
                await entered.wait()
                assert await hass.config_entries.async_unload(entry.entry_id)
                require_replacement(hass)
                release.set()
                with pytest.raises(ServiceValidationError, match="No update submitted"):
                    await action
        finally:
            release.set()
            if not action.done():
                action.cancel()
                await asyncio.gather(action, return_exceptions=True)
    assert schedule_calls(respx_router) == [("GET", f"Bearer {SYNTHETIC_TOKEN}")]
