# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Exercise the reschedule-only service and its selected-account transport."""

import json
from typing import Any
from unittest.mock import patch

import httpx2 as httpx
import pytest
import respx
import yaml
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.const import DOMAIN
from tests.actions.conftest import SECOND_ACCOUNT_NAMESPACE, SECOND_TOKEN
from tests.actions.test_edit_scheduled_message import (
    EDIT,
    IDENTIFIER,
    INTEGRATION,
    PENDING,
    UPDATE_URL,
    call_update,
    require_action,
)
from tests.actions.test_get_scheduled_messages import URL, UUID, LoadEntry
from tests.actions.test_scheduled_message_update_lifecycle import schedule_calls

RESCHEDULE = "reschedule_scheduled_message"
TIME_DATA = {
    "scheduled_message_id": IDENTIFIER,
    "reservation_uuid": UUID,
    "new_send_time": "2099-07-01 15:30",
}
MOVED = {"scheduled_for": "2099-07-01T15:30:00-04:00"}


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-003: reschedule action is not registered",
    strict=True,
)
async def test_lookup_to_reschedule_changes_only_the_verified_local_minute(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Move from winter to summer without reading the time zone from HA."""
    await hass.config.async_set_time_zone("Asia/Tokyo")
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_action(hass, RESCHEDULE)
    neighboring_row = PENDING | {"id": "mock-neighbor"}
    rows = [PENDING.copy(), neighboring_row.copy()]

    def schedule(request: httpx.Request) -> httpx.Response:
        """Return exactly the selected account's reservation schedule."""
        assert request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"
        return httpx.Response(200, json={"data": rows})

    def update(request: httpx.Request) -> httpx.Response:
        """Apply just the reservation-local time and report the new offset."""
        assert request.headers["Authorization"] == f"Bearer {SECOND_TOKEN}"
        assert json.loads(request.content) == {
            "scheduled_for": TIME_DATA["new_send_time"]
        }
        rows[0].update(MOVED)
        return httpx.Response(200, json={"data": rows[0]})

    selected_data = {"config_entry_id": selected.entry_id}
    schedule_route = respx_router.get(URL).mock(side_effect=schedule)
    patch_route = respx_router.patch(UPDATE_URL).mock(side_effect=update)
    result = await hass.services.async_call(
        DOMAIN,
        "get_scheduled_messages",
        {"reservation_uuid": UUID} | selected_data,
        blocking=True,
        return_response=True,
    )
    assert result is not None
    projected = result["messages"]
    assert isinstance(projected, list) and isinstance(projected[0], dict)
    assert set(projected[0]) == {"id", "scheduled_send_time"}
    assert projected[0]["id"] == IDENTIFIER and result["reservation_uuid"] == UUID
    assert (
        await call_update(hass, TIME_DATA | selected_data, service=RESCHEDULE) is None
    )
    assert rows == [PENDING | MOVED, neighboring_row]
    assert schedule_route.call_count == 2 and patch_route.call_count == 1
    assert schedule_calls(respx_router) == [
        (method, f"Bearer {SECOND_TOKEN}") for method in ("GET", "GET", "PATCH")
    ]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-005: reschedule input boundary is missing",
    strict=True,
)
@pytest.mark.parametrize(
    "extra",
    [
        {"message": "Mock private text"},
        {"send_now": True},
        {"timezone": "America/New_York"},
        {"entity_id": "sensor.synthetic_reservation"},
        {"reservation_uuid": "mock-reservation-code"},
        {"reservation_uuid": []},
        {"scheduled_message_id": " "},
        {"mock-private-unknown-key": "mock-private-value"},
    ],
)
async def test_reschedule_rejects_unapproved_fields_and_invalid_targets(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    extra: dict[str, Any],
) -> None:
    """Validate before GET and never use a sensor or replacement text."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    with pytest.raises(ServiceValidationError, match="No update submitted") as failure:
        await call_update(hass, TIME_DATA | extra, service=RESCHEDULE)
    assert failure.value.__context__ is failure.value.__cause__ is None
    assert not schedule_calls(respx_router)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-007: reservation preflight is not wired",
    strict=True,
)
@pytest.mark.parametrize(
    ("rows", "guidance"),
    [
        ([], "lookup"),
        ([PENDING | {"id": "mock-other-reservation-message"}], "lookup"),
        ([PENDING, PENDING], "lookup"),
        ([PENDING | {"failed": True}], "not editable"),
        ([PENDING | {"sent_at": PENDING["scheduled_for"]}], "not editable"),
        ([PENDING | {"cancelled_at": PENDING["scheduled_for"]}], "not editable"),
        ([PENDING | {"scheduled_for": "2000-01-15T11:00:00-05:00"}], "not editable"),
        ([PENDING, {}], "complete schedule"),
    ],
)
async def test_preflight_must_verify_one_pending_reservation_match(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    rows: list[dict[str, object]],
    guidance: str,
) -> None:
    """Reject absent, duplicate, incomplete, terminal or wrong-reservation rows."""
    await loaded_config_entry_factory(hass)
    require_action(hass, RESCHEDULE)
    route = respx_router.get(URL).respond(200, json={"data": rows})
    with pytest.raises(
        HomeAssistantError, match=rf"(?is)no update submitted.*{guidance}"
    ):
        await call_update(hass, TIME_DATA, service=RESCHEDULE)
    assert route.call_count == 1
    assert [method for method, _ in schedule_calls(respx_router)] == ["GET"]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-009: reschedule outcome mapping is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("leg", "status", "guide"),
    [
        ("GET", 401, "reauthenticate"),
        ("GET", 403, "access"),
        ("GET", 404, "lookup"),
        ("GET", 429, "19 seconds"),
        ("GET", 503, "complete schedule"),
        ("PATCH", 401, "reauthenticate"),
        ("PATCH", 403, "access"),
        ("PATCH", 429, "19 seconds"),
        ("PATCH", 200, "check the message in Hospitable"),
    ],
)
async def test_two_leg_outcomes_are_private_and_not_replayed(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    leg: str,
    status: int,
    guide: str,
) -> None:
    """Keep 401 reauth scoped; distinguish a preflight failure from a possible write."""
    await loaded_config_entry_factory(hass)
    selected = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_action(hass, RESCHEDULE)
    headers = {"Retry-After": "19"}
    if leg == "GET":
        respx_router.get(URL).respond(status, headers=headers)
    else:
        respx_router.get(URL).respond(200, json={"data": [PENDING]})
        respx_router.patch(UPDATE_URL).respond(
            status,
            headers=headers,
            json={"data": PENDING | {"message": "Mock private provider text"}},
        )
    with (
        patch.object(ConfigEntry, "async_start_reauth", autospec=True) as start_reauth,
        pytest.raises(HomeAssistantError, match=rf"(?i){guide}") as failure,
    ):
        try:
            await call_update(
                hass,
                TIME_DATA | {"config_entry_id": selected.entry_id},
                service=RESCHEDULE,
            )
        finally:
            if status == 401:
                start_reauth.assert_called_once_with(selected, hass)
            else:
                start_reauth.assert_not_called()
    assert ("No update submitted" in str(failure.value)) is (leg == "GET")
    assert failure.value.__context__ is failure.value.__cause__ is None
    assert "Mock private provider text" not in str(failure.value)
    verbs = ["GET"] if leg == "GET" else ["GET", "PATCH"]
    assert schedule_calls(respx_router) == [
        (verb, f"Bearer {SECOND_TOKEN}") for verb in verbs
    ]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="TDD red phase: spec 006 FR-001: the two-action lifecycle is missing",
    strict=True,
)
async def test_both_updates_register_and_unload_without_feature_traffic(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Lifecycle only registers handlers; neither action does background work."""
    entry = await loaded_config_entry_factory(hass)
    for service in (EDIT, RESCHEDULE):
        require_action(hass, service)
        registered = hass.services.async_services_for_domain(DOMAIN)[service]
        assert registered.supports_response is SupportsResponse.NONE
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    require_action(hass, RESCHEDULE)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, RESCHEDULE)
    assert not hass.services.has_service(DOMAIN, EDIT)
    assert not schedule_calls(respx_router)


@pytest.mark.xfail(
    raises=KeyError,
    reason="TDD red phase: spec 006 FR-013: localized reschedule help is missing",
    strict=True,
)
def test_reschedule_help_explains_lookup_zone_and_dst() -> None:
    """Show source IDs, account choice, local-minute grammar and DST guidance."""
    declared = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
    fields = declared[RESCHEDULE]["fields"]
    assert set(fields) == set(TIME_DATA) | {"config_entry_id"}
    for filename in ("strings.json", "translations/en.json"):
        services = json.loads((INTEGRATION / filename).read_text())["services"]
        action = services[RESCHEDULE]
        assert "not send immediately" in action["description"].lower()
        labels = action["fields"]
        assert "lookup" in labels["reservation_uuid"]["description"].lower()
        assert "lookup" in labels["scheduled_message_id"]["description"].lower()
        assert "account" in labels["config_entry_id"]["description"].lower()
        description = labels["new_send_time"]["description"]
        for term in ("YYYY-MM-DD HH:mm", "local", "skipped", "repeated"):
            assert term in description
