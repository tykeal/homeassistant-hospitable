# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Exercise the text-only scheduled-message action through Home Assistant."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2 as httpx
import pytest
import respx
import yaml
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.const import DOMAIN
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_get_scheduled_messages import URL, UUID, LoadEntry

EDIT = "edit_scheduled_message"
IDENTIFIER = " mock-message/first%2F? "
TEXT = "  Mock revised guest note\ncafé  "
UPDATE_URL = f"{BASE_URL}/scheduled-messages/%20mock-message%2Ffirst%252F%3F%20"
EDIT_DATA = {"scheduled_message_id": IDENTIFIER, "message": TEXT}
INTEGRATION = Path(__file__).resolve().parents[2] / "custom_components" / DOMAIN
PENDING = {
    "id": IDENTIFIER,
    "scheduled_for": "2099-01-15T11:00:00-05:00",
    "timezone": "America/New_York",
    "failed": False,
    "message": "Mock prior guest note",
}


def require_action(hass: HomeAssistant, service: str = EDIT) -> None:
    """Expose missing registration before expecting any HA validation error."""
    assert hass.services.has_service(DOMAIN, service), f"{service} is not registered"


async def call_update(
    hass: HomeAssistant, data: dict[str, Any], *, service: str = EDIT
) -> ServiceResponse | None:
    """Invoke a no-response update through the real service registry."""
    return await hass.services.async_call(DOMAIN, service, data, blocking=True)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-002: edit action is not registered",
    strict=True,
)
async def test_lookup_to_edit_changes_one_field_and_no_neighbor(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Use just lookup and edit, changing one text field in a synthetic schedule."""
    await loaded_config_entry_factory(hass)
    require_action(hass)
    original = PENDING.copy()
    neighbor = PENDING | {"id": "mock-neighbor", "message": "Mock neighboring note"}
    rows = [original.copy(), neighbor.copy()]
    lookup = respx_router.get(URL).respond(200, json={"data": rows})

    def update(request: httpx.Request) -> httpx.Response:
        """Model the official contract preserving all omitted fields."""
        assert request.headers["Authorization"] == f"Bearer {SYNTHETIC_TOKEN}"
        assert request.url.raw_path == httpx.URL(UPDATE_URL).raw_path
        change = json.loads(request.content)
        assert change == {"message": TEXT}
        rows[0].update(change)
        return httpx.Response(200, json={"data": rows[0]})

    route = respx_router.patch(UPDATE_URL).mock(side_effect=update)
    before = len(respx_router.calls)
    result = await hass.services.async_call(
        DOMAIN,
        "get_scheduled_messages",
        {"reservation_uuid": UUID},
        blocking=True,
        return_response=True,
    )
    assert result is not None
    projected = result["messages"]
    assert isinstance(projected, list) and isinstance(projected[0], dict)
    assert set(projected[0]) == {"id", "scheduled_send_time"}
    target = projected[0]["id"]
    assert target == IDENTIFIER
    assert (
        await call_update(hass, {"scheduled_message_id": target, "message": TEXT})
        is None
    )
    assert lookup.call_count == route.call_count == 1
    assert len(respx_router.calls) == before + 2
    assert rows == [original | {"message": TEXT}, neighbor]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-005: edit validation boundary is missing",
    strict=True,
)
@pytest.mark.parametrize(
    "data",
    [
        {"message": TEXT},
        {"scheduled_message_id": IDENTIFIER},
        EDIT_DATA | {"scheduled_message_id": ""},
        EDIT_DATA | {"scheduled_message_id": []},
        EDIT_DATA | {"message": " \n\t"},
        EDIT_DATA | {"message": 1},
        EDIT_DATA | {"config_entry_id": None},
        EDIT_DATA | {"config_entry_id": " \n "},
        EDIT_DATA | {"send_now": True},
        EDIT_DATA | {"new_send_time": "2099-07-01 15:30"},
        EDIT_DATA | {"reservation_uuid": UUID},
        EDIT_DATA | {"mock-private-unknown-key": "mock-private-value"},
    ],
)
async def test_edit_rejects_invalid_data_before_http(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    data: dict[str, Any],
) -> None:
    """Never contact Hospitable with invalid action fields or field values."""
    await loaded_config_entry_factory(hass)
    require_action(hass)
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="No update submitted"):
        await call_update(hass, data)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-008: edit outcome mapping is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "guide"),
    [
        (400, "pending schedule"),
        (401, "reauthenticate"),
        (403, "access"),
        (404, "selected account or is no longer available"),
        (429, "17 seconds"),
        (503, "check the message in Hospitable"),
    ],
)
async def test_edit_reports_outcome_without_fallback_or_replay(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    status: int,
    guide: str,
) -> None:
    """Give a fixed actionable error, reauthenticating only a selected 401."""
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_action(hass)
    route = respx_router.patch(UPDATE_URL).respond(
        status,
        json={"message": "Mock provider feedback"},
        headers={"Retry-After": "17"},
    )
    before = len(respx_router.calls)
    data = EDIT_DATA | {"config_entry_id": selected.entry_id}
    with patch.object(ConfigEntry, "async_start_reauth", autospec=True) as start_reauth:
        with pytest.raises(HomeAssistantError, match=rf"(?i){guide}") as caught:
            await call_update(hass, data)
        if status == 401:
            start_reauth.assert_called_once_with(selected, hass)
        else:
            start_reauth.assert_not_called()
    assert caught.value.__context__ is caught.value.__cause__ is None
    assert route.call_count == 1
    assert len(respx_router.calls) == before + 1
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"
    if status == 429:
        with pytest.raises(HomeAssistantError, match="No update submitted"):
            await call_update(hass, data)
        assert len(respx_router.calls) == before + 1
    if status == 503:
        assert "No update submitted" not in str(caught.value)


@pytest.mark.xfail(
    raises=KeyError,
    reason="TDD red phase: spec 006 FR-013: edit action help is missing",
    strict=True,
)
def test_edit_help_explains_lookup_account_and_no_immediate_send() -> None:
    """Offer a matching selector schema and localized edit-only action help."""
    services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
    fields = services[EDIT]["fields"]
    assert set(fields) == {"config_entry_id", "scheduled_message_id", "message"}
    assert fields["config_entry_id"]["selector"] == {
        "config_entry": {"integration": DOMAIN}
    }
    assert fields["scheduled_message_id"]["required"] is True
    assert fields["message"]["required"] is True
    for filename in ("strings.json", "translations/en.json"):
        action = json.loads((INTEGRATION / filename).read_text())["services"][EDIT]
        assert "not send immediately" in action["description"].lower()
        assert (
            "lookup" in action["fields"]["scheduled_message_id"]["description"].lower()
        )
        assert "account" in action["fields"]["config_entry_id"]["description"].lower()
