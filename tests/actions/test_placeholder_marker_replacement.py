# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Check marker-only replacement from native service inputs to mocked HTTP."""

import asyncio
import json
from typing import Any

import httpx2 as httpx
import pytest
import respx
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.api.auth import StaticTokenProvider
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_edit_scheduled_message import UPDATE_URL
from tests.actions.test_get_scheduled_messages import URL, UUID, LoadEntry
from tests.actions.test_placeholder_explicit_replacement import (
    MARKER,
    ORIGINAL,
    ROW,
    VALUE,
    assert_sanitized,
    call_replacement,
    provider_calls,
)

_DATA = {"reservation_uuid": UUID, "replacements": [[MARKER, VALUE], ["[EXTRA]", ""]]}
_MATCH = ROW | {"message": f"{ORIGINAL}[EXTRA]"}
_SUBSET = ROW | {"id": "subset", "message": ORIGINAL}
_TERMINAL = ROW | {"id": "terminal", "failed": True, "message": None}


@pytest.mark.xfail(
    raises=ServiceValidationError,
    reason="T022 / spec 007 FR-005, FR-007: omitted IDs never reach selection",
    strict=True,
)
@pytest.mark.parametrize("multiple", [False, True])
async def test_marker_only_edits_one_match_under_exactly_one_account(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    multiple: bool,
) -> None:
    """Ignore subset and terminal rows and never read the other account."""
    await loaded_config_entry_factory(hass)
    data = _DATA
    chosen_token = SYNTHETIC_TOKEN
    if multiple:
        selected = await loaded_config_entry_factory(
            hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
        )
        data = _DATA | {"config_entry_id": selected.entry_id}
        chosen_token = SECOND_TOKEN
    # The same markers would be available under either set of credentials.
    respx_router.get(URL).respond(200, json={"data": [_SUBSET, _TERMINAL, _MATCH]})
    expected = ORIGINAL.replace(MARKER, VALUE)

    def confirm(request: httpx.Request) -> httpx.Response:
        """Require exactly one changed field and the original instant."""
        assert json.loads(request.content) == {"message": expected}
        return httpx.Response(200, json={"data": _MATCH | {"message": expected}})

    respx_router.patch(UPDATE_URL).mock(side_effect=confirm)
    assert await call_replacement(hass, data) is None
    calls = provider_calls(respx_router)
    assert [call[0] for call in calls] == ["GET", "PATCH"]
    assert all(call[2] == f"Bearer {chosen_token}" for call in calls)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T022 / spec 007 FR-006, FR-007, FR-008: omission evidence not evaluated",
    strict=True,
)
@pytest.mark.parametrize(
    ("envelope", "data", "guide"),
    [
        ({"data": []}, _DATA, "Check the reservation and markers"),
        ({"data": [_SUBSET]}, _DATA, "Check the reservation and markers"),
        (
            {"data": [_MATCH | {"id": "also-match"}, _MATCH]},
            _DATA,
            "fresh lookup ID",
        ),
        (
            {"data": [_MATCH], "meta": {"has_more": True}},
            _DATA,
            "complete schedule",
        ),
        (
            {"data": [_MATCH, _MATCH | {"failed": True}]},
            _DATA,
            "ID is not unique",
        ),
        (
            {"data": [_MATCH, _SUBSET | {"message": None}]},
            _DATA,
            "read all pending message text",
        ),
        (
            {"data": [ROW | {"message": "aaa"}]},
            _DATA | {"replacements": ["aa", "x"]},
            "do not overlap",
        ),
    ],
)
async def test_marker_only_failure_uses_scoped_evidence_without_writing(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    envelope: dict[str, Any],
    data: dict[str, Any],
    guide: str,
) -> None:
    """Distinguish unsafe complete evidence from a failed scoped read."""
    await loaded_config_entry_factory(hass)
    respx_router.get(URL).respond(200, json=envelope)
    with pytest.raises(HomeAssistantError) as exc:
        await call_replacement(hass, data)
    assert [call[0] for call in provider_calls(respx_router)] == ["GET"]
    assert "No update submitted" in str(exc.value)
    assert guide in str(exc.value)
    assert_sanitized(exc.value)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T022 / spec 007 FR-005: missing IDs bypass normal account binding",
    strict=True,
)
@pytest.mark.parametrize(
    ("extra", "guide"),
    [
        ({}, "config_entry_id"),
        ({"config_entry_id": "mock-private-account"}, "No loaded"),
    ],
)
async def test_marker_only_resolves_account_before_http(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    extra: dict[str, str],
    guide: str,
) -> None:
    """Return the correct account error without making a request or falling back."""
    await loaded_config_entry_factory(hass)
    await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError) as exc:
        await call_replacement(hass, _DATA | extra)
    assert "No update submitted" in str(exc.value)
    assert guide in str(exc.value)
    assert "mock-private-account" not in str(exc.value)
    assert_sanitized(exc.value)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T022 / spec 007 FR-009, FR-010: omitted IDs never reach PATCH admission",
    strict=True,
)
async def test_marker_only_rechecks_cooldown_after_auth(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail without PATCH when another update throttles the pinned account."""
    entry = await loaded_config_entry_factory(hass)
    route = respx_router.get(URL).respond(200, json={"data": [_MATCH]})
    cooldown = entry.runtime_data["schedule_cooldown"]

    async def token(_provider: StaticTokenProvider) -> str:
        """Move the cooldown into the window after the one scoped read."""
        await asyncio.sleep(0)
        if route.called:
            cooldown.throttle(
                httpx.Response(429, headers={"Retry-After": "120"}), UPDATE_URL
            )
        return SYNTHETIC_TOKEN

    monkeypatch.setattr(StaticTokenProvider, "get_token", token)
    with pytest.raises(HomeAssistantError) as exc:
        await call_replacement(hass, _DATA)
    assert [call[0] for call in provider_calls(respx_router)] == ["GET"]
    assert "No update submitted" in str(exc.value)
    assert "120 seconds" in str(exc.value)
    assert_sanitized(exc.value)
