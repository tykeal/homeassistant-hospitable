# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Exercise real registry calls against a mocked scoped schedule and update."""

import asyncio
import json
from datetime import datetime
from typing import Any
from unittest.mock import Mock, patch

import httpx2 as httpx
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hospitable.actions import scheduled_message_placeholders
from custom_components.hospitable.api import write_client
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.const import DOMAIN
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_edit_scheduled_message import IDENTIFIER, PENDING, UPDATE_URL
from tests.actions.test_get_scheduled_messages import URL, UUID, LoadEntry

SERVICE = "replace_scheduled_message_placeholders"
MARKER = "<CODE>"
VALUE = " 0007 "
ORIGINAL = f"prefix {MARKER} café {MARKER}"
EXPECTED = f"prefix {VALUE} café {VALUE}"
ROW = PENDING | {"message": ORIGINAL}
DATA = {
    "reservation_uuid": UUID,
    "scheduled_message_id": IDENTIFIER,
    "replacements": [MARKER, VALUE],
}


def require_replacement(hass: HomeAssistant) -> None:
    """Check registration before making assertions about HA error classes."""
    assert hass.services.has_service(DOMAIN, SERVICE), f"{SERVICE} is not registered"


async def call_replacement(
    hass: HomeAssistant, data: dict[Any, Any], *, return_response: bool = False
) -> ServiceResponse:
    """Call only the replacement action through HA's real registry."""
    return await hass.services.async_call(
        DOMAIN, SERVICE, data, blocking=True, return_response=return_response
    )


def provider_calls(router: respx.Router) -> list[tuple[str, str, str]]:
    """Collect scheduled-message methods, paths and selected credentials."""
    return [
        (
            call.request.method,
            call.request.url.raw_path.decode(),
            call.request.headers["Authorization"],
        )
        for call in router.calls
        if "/scheduled-messages" in call.request.url.path
    ]


def assert_sanitized(error: HomeAssistantError) -> None:
    """Verify neither the message content nor an underlying exception is exposed."""
    assert error.__context__ is error.__cause__ is None
    for private in (
        IDENTIFIER,
        MARKER,
        VALUE,
        UUID,
        "mock-provider-secret",
        SECOND_TOKEN,
    ):
        assert private not in str(error)


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-006, FR-009: explicit one-PATCH action is absent",
    strict=True,
)
@pytest.mark.parametrize("neighbor_body", [ORIGINAL, None, {"mock": "unreadable"}])
async def test_explicit_replacement_only_changes_the_target(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    neighbor_body: object,
) -> None:
    """Accept the explicit match regardless of unrelated readable state."""
    await loaded_config_entry_factory(hass)
    entry = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_replacement(hass)
    neighbor = ROW | {"id": "unrelated", "message": neighbor_body}
    respx_router.get(URL).respond(200, json={"data": [neighbor, ROW]})

    def confirm(request: httpx.Request) -> httpx.Response:
        """Model the provider's exact confirmation of a text-only change."""
        assert json.loads(request.content) == {"message": EXPECTED}
        return httpx.Response(200, json={"data": ROW | {"message": EXPECTED}})

    respx_router.patch(UPDATE_URL).mock(side_effect=confirm)
    data = DATA | {"config_entry_id": entry.entry_id}
    assert await call_replacement(hass, data) is None
    assert provider_calls(respx_router) == [
        ("GET", httpx.URL(URL).raw_path.decode(), f"Bearer {SECOND_TOKEN}"),
        ("PATCH", httpx.URL(UPDATE_URL).raw_path.decode(), f"Bearer {SECOND_TOKEN}"),
    ]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-006, FR-008: failed explicit preflight is absent",
    strict=True,
)
@pytest.mark.parametrize(
    ("status", "envelope", "data"),
    [
        (206, {"data": [ROW]}, DATA),
        (200, {"data": [ROW], "meta": {"has_more": True}}, DATA),
        (200, {"data": [ROW | {"failed": "no"}]}, DATA),
        (404, {"message": "mock-provider-secret"}, DATA),
        (200, {"data": [ROW | {"id": "different"}]}, DATA),
        (200, {"data": [ROW | {"message": "<ELSE>"}]}, DATA),
        (200, {"data": [ROW, ROW | {"failed": True}]}, DATA),
        (200, {"data": [ROW | {"failed": True}]}, DATA),
        (200, {"data": [ROW | {"scheduled_for": "2000-01-01T00:00:00Z"}]}, DATA),
        (
            200,
            {"data": [ROW | {"message": "aaa"}]},
            DATA | {"replacements": ["aa", "x"]},
        ),
        (
            200,
            {"data": [ROW | {"message": " <CODE>\n"}]},
            DATA | {"replacements": [MARKER, ""]},
        ),
    ],
)
async def test_explicit_preflight_failures_submit_no_update(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    status: int,
    envelope: dict[str, Any],
    data: dict[str, Any],
) -> None:
    """Never write for an incomplete, unsafe or nonmatching scoped snapshot."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    respx_router.get(URL).respond(status, json=envelope)
    with pytest.raises(HomeAssistantError, match="No update submitted") as exc:
        await call_replacement(hass, data)
    assert_sanitized(exc.value)
    assert [call[0] for call in provider_calls(respx_router)] == ["GET"]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-005, FR-010, FR-011: safe leg-specific errors absent",
    strict=True,
)
@pytest.mark.parametrize(
    ("leg", "status", "guidance"),
    [
        ("GET", 401, "[Rr]eauthenticate"),
        ("GET", 403, "access"),
        ("GET", 429, "17 seconds"),
        ("PATCH", 400, "pending schedule"),
        ("PATCH", 401, "[Rr]eauthenticate"),
        ("PATCH", 403, "access"),
        ("PATCH", 404, "selected account"),
        ("PATCH", 429, "17 seconds"),
        ("PATCH", 503, "Check the message in Hospitable"),
        ("PATCH", 200, "Check the message in Hospitable"),
    ],
)
async def test_replacement_errors_distinguish_preflight_and_dispatch(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    leg: str,
    status: int,
    guidance: str,
) -> None:
    """Report one attempt, fixed guidance, and selected-entry reauth only on 401."""
    await loaded_config_entry_factory(hass)
    entry = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_replacement(hass)
    get = respx_router.get(URL).respond(200, json={"data": [ROW]})
    patch_route = respx_router.patch(UPDATE_URL)
    (get if leg == "GET" else patch_route).respond(
        status, json={"message": "mock-provider-secret"}, headers={"Retry-After": "17"}
    )
    with patch.object(ConfigEntry, "async_start_reauth", autospec=True) as reauth:
        with pytest.raises(HomeAssistantError, match=guidance) as exc:
            await call_replacement(hass, DATA | {"config_entry_id": entry.entry_id})
        if status == 401:
            reauth.assert_called_once_with(entry, hass)
        else:
            reauth.assert_not_called()
    assert_sanitized(exc.value)
    assert ("No update submitted" in str(exc.value)) is (leg == "GET")
    if status == 429 and leg == "PATCH":
        assert "reject" in str(exc.value).lower()
    expected = ["GET"] if leg == "GET" else ["GET", "PATCH"]
    assert [call[0] for call in provider_calls(respx_router)] == expected
    assert all(
        call[2] == f"Bearer {SECOND_TOKEN}" for call in provider_calls(respx_router)
    )


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-006, FR-009: exact time admission is absent",
    strict=True,
)
@pytest.mark.parametrize("crossing", ["never", "transform", "auth"])
async def test_replacement_uses_the_exact_original_instant_at_dispatch(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    monkeypatch: pytest.MonkeyPatch,
    crossing: str,
) -> None:
    """Admit a positive submicrosecond difference unless it elapses before PATCH."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    from custom_components.hospitable.actions import (  # type: ignore[attr-defined]
        replace_scheduled_message_placeholders,
    )

    early = datetime.fromisoformat("2030-01-02T00:00:00Z")
    late = datetime.fromisoformat("2030-01-02T00:00:00.000001Z")
    clock = Mock()
    clock.now.return_value = early
    monkeypatch.setattr(write_client, "datetime", clock)
    monkeypatch.setattr(replace_scheduled_message_placeholders, "datetime", clock)
    row = ROW | {"scheduled_for": "2030-01-02T00:00:00.00000001Z"}
    get = respx_router.get(URL).respond(200, json={"data": [row]})
    respx_router.patch(UPDATE_URL).respond(
        200, json={"data": row | {"message": EXPECTED}}
    )
    transform = scheduled_message_placeholders.apply_literal_replacements

    def edit(body: str, pairs: tuple[tuple[str, str], ...]) -> str:
        """Advance the clock during editing without touching the real wall clock."""
        result = transform(body, pairs)
        if crossing == "transform":
            clock.now.return_value = late
        return result

    async def token(_provider: StaticTokenProvider) -> str:
        """Yield during authentication and optionally cross the exact instant."""
        await asyncio.sleep(0)
        if crossing == "auth" and get.called:
            clock.now.return_value = late
        return SYNTHETIC_TOKEN

    monkeypatch.setattr(
        scheduled_message_placeholders, "apply_literal_replacements", edit
    )
    monkeypatch.setattr(StaticTokenProvider, "get_token", token)
    if crossing == "never":
        assert await call_replacement(hass, DATA) is None
    else:
        with pytest.raises(HomeAssistantError, match="No update submitted") as exc:
            await call_replacement(hass, DATA)
        assert_sanitized(exc.value)
    assert [call[0] for call in provider_calls(respx_router)] == (
        ["GET", "PATCH"] if crossing == "never" else ["GET"]
    )


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-005, FR-010: pinned pre-dispatch admission is absent",
    strict=True,
)
@pytest.mark.parametrize("change", ["reload", "cooldown"])
async def test_replacement_rechecks_the_pinned_entry_and_cooldown(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Stop after the GET if its original runtime or update admission changes."""
    entry = await loaded_config_entry_factory(hass)
    require_replacement(hass)
    get = respx_router.get(URL).respond(200, json={"data": [ROW]})
    runtime = entry.runtime_data

    async def token(_provider: StaticTokenProvider) -> str:
        """Simulate a new load or a parallel update's throttle while awaiting auth."""
        await asyncio.sleep(0)
        if get.called and change == "reload":
            entry.runtime_data = runtime.copy()
        elif get.called:
            runtime["schedule_cooldown"].throttle(
                httpx.Response(429, headers={"Retry-After": "90"}), UPDATE_URL
            )
        return SYNTHETIC_TOKEN

    monkeypatch.setattr(StaticTokenProvider, "get_token", token)
    guide = (
        "No update submitted.*90 seconds"
        if change == "cooldown"
        else "No update submitted"
    )
    try:
        with pytest.raises(HomeAssistantError, match=guide) as exc:
            await call_replacement(hass, DATA)
        assert_sanitized(exc.value)
    finally:
        entry.runtime_data = runtime
    assert [call[0] for call in provider_calls(respx_router)] == ["GET"]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-005: replacement account binding is absent",
    strict=True,
)
@pytest.mark.parametrize("target", ["ambiguous", "unknown", "unloaded"])
async def test_unusable_replacement_account_never_reaches_http(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    target: str,
) -> None:
    """Fail without HTTP, rather than falling back to another loaded account."""
    await loaded_config_entry_factory(hass)
    entry = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    require_replacement(hass)
    data = DATA
    if target == "unloaded":
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        data = DATA | {"config_entry_id": entry.entry_id}
    elif target == "unknown":
        data = DATA | {"config_entry_id": "mock-private-account"}
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="No update submitted") as exc:
        await call_replacement(hass, data)
    assert_sanitized(exc.value)
    assert "mock-private-account" not in str(exc.value)
    assert len(respx_router.calls) == before
