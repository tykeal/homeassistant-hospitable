# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Define integration privacy boundaries without claiming HA trace redaction."""

import logging
import traceback

import httpx2 as httpx
import pytest
import respx
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.helpers.trace import trace_get

from custom_components.hospitable.const import DOMAIN
from custom_components.hospitable.diagnostics import async_get_config_entry_diagnostics
from tests.actions.conftest import SYNTHETIC_TOKEN
from tests.actions.test_edit_scheduled_message import IDENTIFIER, UPDATE_URL
from tests.actions.test_get_scheduled_messages import URL, UUID, LoadEntry
from tests.actions.test_placeholder_explicit_replacement import (
    ROW,
    SERVICE,
    provider_calls,
)

_BODY = "synthetic-private-resolved <PRIVATE>"
_HEADER = "synthetic-private-header"
_CONTEXT = "synthetic-private-provider-context"
_VALUE = "synthetic-private-input-value"
_ERROR = "synthetic-private-nested-error"


@pytest.mark.parametrize("opt_in", [False, True])
async def test_only_explicit_body_opt_in_adds_text_to_ha_response_and_trace(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    opt_in: bool,
) -> None:
    """HA may trace opted-in responses, but not unprojected provider fields."""
    entry = await loaded_config_entry_factory(hass)
    respx_router.get(URL).respond(
        200,
        json={"data": [ROW | {"message": _BODY, "guest": {"note": _CONTEXT}}]},
        headers={"X-Synthetic": _HEADER},
    )
    sequence = await async_validate_actions_config(
        hass,
        cv.SCRIPT_SCHEMA(
            [
                {
                    "action": f"{DOMAIN}.get_scheduled_messages",
                    "data": {"reservation_uuid": UUID, "include_message": opt_in},
                    "response_variable": "lookup",
                },
                {"variables": {"observed": "{{ lookup.found }}"}},
            ]
        ),
    )
    trace_get()
    try:
        result = await Script(
            hass, sequence, "Synthetic private lookup", "script"
        ).async_run(context=Context())
        assert result is not None
        observed_trace = repr(trace_get(False))
    finally:
        trace_get()
    reply = result.variables["lookup"]
    row = {"id": IDENTIFIER, "scheduled_send_time": ROW["scheduled_for"]}
    assert reply == {
        "reservation_uuid": UUID,
        "found": True,
        "messages": [row | {"message": _BODY} if opt_in else row],
    }
    assert (_BODY in observed_trace) is opt_in
    assert all(secret not in observed_trace for secret in (_CONTEXT, _HEADER))
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    persisted = repr((entry.runtime_data, hass.states.async_all(), diagnostics))
    assert all(secret not in persisted for secret in (_BODY, _CONTEXT, _HEADER))


async def test_lost_confirmation_does_not_leak_or_replay(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Check nested transport errors, private protocol logs, and no read-back."""
    entry = await loaded_config_entry_factory(hass)
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    row = ROW | {"message": _BODY, "guest": {"note": _CONTEXT}}
    respx_router.get(URL).respond(
        200, json={"data": [row]}, headers={"X-Synthetic": _HEADER}
    )

    def lose_confirmation(request: httpx.Request) -> httpx.Response:
        """Simulate a nested connection failure after a single PATCH dispatch."""
        logging.getLogger("httpcore2.http11").debug(
            "Synthetic private protocol event: %s %s %s",
            request.headers["Authorization"],
            request.content,
            _HEADER,
        )
        try:
            raise RuntimeError(_ERROR)
        except RuntimeError as exc:
            raise httpx.ReadError(_CONTEXT, request=request) from exc

    respx_router.patch(UPDATE_URL).mock(side_effect=lose_confirmation)
    sequence = cv.SCRIPT_SCHEMA(
        [
            {
                "action": f"{DOMAIN}.{SERVICE}",
                "data": {
                    "reservation_uuid": UUID,
                    "scheduled_message_id": IDENTIFIER,
                    "replacements": ["<PRIVATE>", _VALUE],
                },
            }
        ]
    )
    script = Script(
        hass, sequence, "Synthetic private edit", "script", log_exceptions=False
    )
    trace_get()
    try:
        with pytest.raises(
            HomeAssistantError, match="Check the message in Hospitable"
        ) as exc:
            await script.async_run(context=Context())
        observed_trace = repr(trace_get(False))
    finally:
        trace_get()
    assert (
        _VALUE in observed_trace
    )  # This is HA's action input, not integration output.
    assert all(
        secret not in observed_trace for secret in (_BODY, _CONTEXT, _HEADER, _ERROR)
    )
    assert "No update submitted" not in str(exc.value)
    assert exc.value.__cause__ is exc.value.__context__ is None
    assert [call[0] for call in provider_calls(respx_router)] == ["GET", "PATCH"]
    logging.getLogger("httpcore2.http11").debug("Unrelated mock protocol event")
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    observed = repr((diagnostics, entry.runtime_data, hass.states.async_all()))
    observed += "".join(traceback.format_exception(exc.value))
    logs = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(
            ("custom_components.hospitable", "httpx2", "httpcore2")
        )
    )
    assert "Unrelated mock protocol event" in logs
    for secret in (
        _BODY,
        _CONTEXT,
        _HEADER,
        _VALUE,
        _ERROR,
        SYNTHETIC_TOKEN,
        UPDATE_URL,
    ):
        assert secret not in observed + logs
