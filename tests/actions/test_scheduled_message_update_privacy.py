# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Prove synthetic schedule-update data does not escape on success or failure."""

import logging
import traceback

import pytest
import respx
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.diagnostics import async_get_config_entry_diagnostics
from tests.actions.conftest import SYNTHETIC_TOKEN
from tests.actions.test_edit_scheduled_message import (
    EDIT_DATA,
    IDENTIFIER,
    PENDING,
    TEXT,
    UPDATE_URL,
    call_update,
    require_action,
)
from tests.actions.test_get_scheduled_messages import LoadEntry


async def test_update_observables_discard_caller_and_provider_details(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Do not echo action fields, provider data, request target, or token."""
    entry = await loaded_config_entry_factory(hass)
    require_action(hass)
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    unknown = "mock-private-unknown-key"
    invalid_account = "mock-private-account"
    private_guest = "mock-schedule-contact@example.invalid"
    private_provider = "Mock private feedback"
    before = len(respx_router.calls)
    failures: list[HomeAssistantError] = []
    for extra in ({"config_entry_id": invalid_account}, {unknown: private_guest}):
        with pytest.raises(ServiceValidationError) as error:
            await call_update(hass, EDIT_DATA | extra)
        failures.append(error.value)
    assert len(respx_router.calls) == before
    payload = {
        "data": PENDING | {"message": TEXT, "guest": private_guest},
        "context": private_provider,
    }
    route = respx_router.patch(UPDATE_URL).respond(200, json=payload)
    assert await call_update(hass, EDIT_DATA) is None
    route.respond(
        200,
        json=payload | {"data": PENDING | {"message": private_provider}},
        headers={"X-Mock-Private": private_guest},
    )
    with pytest.raises(HomeAssistantError) as unconfirmed:
        await call_update(hass, EDIT_DATA)
    failures.append(unconfirmed.value)
    assert route.call_count == 2
    for failure in failures:
        assert failure.__context__ is failure.__cause__ is None
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    observed = repr((diagnostics, hass.states.async_all(), entry.runtime_data))
    # Home Assistant owns its service-call bus; verify integration and HTTP emitters.
    observed += repr([traceback.format_exception(e) for e in failures])
    observed += "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(
            ("custom_components.hospitable", "httpx2", "httpcore2")
        )
    )
    assert (
        "Invalid data for service call hospitable.edit_scheduled_message"
        not in caplog.text
    )
    for private in (
        IDENTIFIER,
        UPDATE_URL,
        SYNTHETIC_TOKEN,
        TEXT,
        unknown,
        invalid_account,
        private_guest,
        private_provider,
    ):
        assert private not in observed
