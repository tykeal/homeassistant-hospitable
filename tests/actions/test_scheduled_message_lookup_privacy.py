# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify strict schedule lookup input and private account-scoped failures."""

import logging
import traceback
from typing import Any
from unittest.mock import patch

import probatio
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.api import scheduled_messages
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_get_scheduled_messages import (
    TARGET,
    URL,
    UUID,
    LoadEntry,
    _call,
)

PRIVATE = "synthetic-lookup-input-value"
PRIVATE_KEY = "synthetic-lookup-private-key"
PROVIDER = "synthetic-lookup-provider-detail"
OPTED_IN = TARGET | {"include_message": True}


def _assert_safe(
    error: HomeAssistantError, caplog: pytest.LogCaptureFixture, *sentinels: str
) -> None:
    """Check exceptions and logs without claiming to redact HA's trace/events."""
    assert error.__cause__ is error.__context__ is None
    observed = f"{error!r} {traceback.format_exception(error)} {caplog.text}"
    for sentinel in sentinels:
        assert sentinel not in observed
    assert (
        "Invalid data for service call hospitable.get_scheduled_messages"
        not in observed
    )


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T011 / spec 007 FR-001, FR-012: strict private schema is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("data", "match"),
    [
        (TARGET | {"include_message": 1}, "include_message.*boolean"),
        (TARGET | {"include_message": 0}, "include_message.*boolean"),
        (TARGET | {"include_message": "true"}, "include_message.*boolean"),
        (TARGET | {"include_message": None}, "include_message.*boolean"),
        (TARGET | {"include_message": [PRIVATE]}, "include_message.*boolean"),
        (
            TARGET | {"include_message": {PRIVATE_KEY: PRIVATE}},
            "include_message.*boolean",
        ),
        (TARGET | {PRIVATE_KEY: PRIVATE}, "supported fields"),
        (TARGET | {42: PRIVATE}, "supported fields"),
        (TARGET | {"config_entry_id": {PRIVATE_KEY: PRIVATE}}, "config_entry_id"),
        ({"entity_id": [PRIVATE]}, "entity_id"),
        (OPTED_IN | {"reservation_uuid": [PRIVATE]}, "UUID"),
    ],
)
async def test_invalid_lookup_ingress_cannot_reach_the_registry_debug_catch(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    caplog: pytest.LogCaptureFixture,
    data: dict[Any, Any],
    match: str,
) -> None:
    """Reject arbitrary keys and bad types without raw probatio or remote work."""
    await loaded_config_entry_factory(hass)
    before = len(respx_router.calls)
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    with pytest.raises(ServiceValidationError, match=match) as failure:
        await _call(hass, data)
    _assert_safe(failure.value, caplog, PRIVATE, PRIVATE_KEY)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T011 / spec 007 FR-005: opted-in account selection is missing",
    strict=True,
)
async def test_opted_in_lookup_stays_with_one_loaded_account(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Choose a sole or explicit account without fallback from a bad choice."""
    await loaded_config_entry_factory(hass)
    route = respx_router.get(URL).respond(200, json={"data": []})
    expected = {"reservation_uuid": UUID, "found": True, "messages": []}
    assert await _call(hass, OPTED_IN) == expected
    assert (
        route.calls.last.request.headers["Authorization"] == f"Bearer {SYNTHETIC_TOKEN}"
    )
    second = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="config_entry_id"):
        await _call(hass, OPTED_IN)
    assert len(respx_router.calls) == before
    explicit = OPTED_IN | {"config_entry_id": second.entry_id}
    assert await _call(hass, explicit) == expected
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"
    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="No loaded Hospitable account"):
        await _call(hass, explicit)
    assert len(respx_router.calls) == before
    assert route.call_count == 2


@pytest.mark.xfail(
    raises=probatio.Invalid,
    reason="T011 / spec 007 FR-005, FR-011, FR-012: opted-in error handling is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "match"),
    [(401, "reauthenticate"), (403, "denied access"), (429, "retry in 25 seconds")],
)
async def test_opted_in_lookup_failures_are_private_and_scoped(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
    match: str,
) -> None:
    """Reauth only the chosen 401; block both modes locally after its 429."""
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    monkeypatch.setattr(scheduled_messages, "monotonic", lambda: 100.0)
    route = respx_router.get(URL).respond(
        status,
        json={"reason_phrase": PROVIDER, "message": PRIVATE},
        headers={"X-Hospitable-Trace": PRIVATE, "Retry-After": "25"},
    )
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    before = len(respx_router.calls)
    data = OPTED_IN | {"config_entry_id": selected.entry_id}
    with patch.object(ConfigEntry, "async_start_reauth", autospec=True) as reauth:
        with pytest.raises(HomeAssistantError, match=match) as failure:
            await _call(hass, data)
        assert not isinstance(failure.value, ServiceValidationError)
        _assert_safe(
            failure.value, caplog, PRIVATE, PROVIDER, SYNTHETIC_TOKEN, SECOND_TOKEN
        )
        assert len(respx_router.calls) == before + 1
        assert route.call_count == 1
        assert (
            route.calls.last.request.headers["Authorization"]
            == f"Bearer {SECOND_TOKEN}"
        )
        if status == 401:
            reauth.assert_called_once_with(selected, hass)
        else:
            reauth.assert_not_called()
        if status == 429:
            with pytest.raises(HomeAssistantError, match=match) as blocked:
                await _call(hass, data | {"include_message": False})
            _assert_safe(blocked.value, caplog, PRIVATE, PROVIDER)
            assert len(respx_router.calls) == before + 1
            assert route.call_count == 1
