# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Check native pair ingress, no-response privacy and explicit-ID help."""

import json
import logging
from typing import Any

import httpx2 as httpx
import pytest
import respx
import yaml
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ServiceValidationError

from custom_components.hospitable.const import DOMAIN
from tests.actions.test_edit_scheduled_message import INTEGRATION, UPDATE_URL
from tests.actions.test_get_scheduled_messages import URL, LoadEntry
from tests.actions.test_placeholder_explicit_replacement import (
    DATA,
    EXPECTED,
    MARKER,
    ORIGINAL,
    ROW,
    SERVICE,
    VALUE,
    assert_sanitized,
    call_replacement,
    provider_calls,
    require_replacement,
)

_PRIVATE = "mock-private-schema-input"


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T017 / spec 007 FR-003, FR-004: native pair ingress is absent",
    strict=True,
)
@pytest.mark.parametrize(
    "pairs",
    [
        [MARKER, VALUE],
        (MARKER, VALUE),
        [[MARKER, VALUE], ["[EXTRA]", ""]],
        ((MARKER, VALUE), ("[EXTRA]", "")),
    ],
)
async def test_replacement_accepts_native_pair_shapes_without_coercion(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    pairs: list[Any] | tuple[Any, ...],
) -> None:
    """Confirm exact whitespace, leading zeroes, deletion, and the opaque ID."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    body = ORIGINAL if isinstance(pairs[0], str) else f"{ORIGINAL}[EXTRA]"
    row = ROW | {"message": body}
    respx_router.get(URL).respond(200, json={"data": [row]})

    def confirm(request: httpx.Request) -> httpx.Response:
        """Require both the exact projected text and the once-encoded ID route."""
        assert json.loads(request.content) == {"message": EXPECTED}
        return httpx.Response(200, json={"data": row | {"message": EXPECTED}})

    respx_router.patch(UPDATE_URL).mock(side_effect=confirm)
    assert await call_replacement(hass, DATA | {"replacements": pairs}) is None
    assert [call[0] for call in provider_calls(respx_router)] == ["GET", "PATCH"]


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T017 / spec 007 FR-004, FR-012: strict private ingress is absent",
    strict=True,
)
@pytest.mark.parametrize(
    "data",
    [
        {key: value for key, value in DATA.items() if key != "reservation_uuid"},
        {key: value for key, value in DATA.items() if key != "replacements"},
        DATA | {"reservation_uuid": _PRIVATE},
        DATA | {"reservation_uuid": 17},
        DATA | {"config_entry_id": None},
        DATA | {"config_entry_id": "\ud800"},
        DATA | {"scheduled_message_id": None},
        DATA | {"scheduled_message_id": " \n\t"},
        DATA | {"scheduled_message_id": 7},
        DATA | {"scheduled_message_id": "\ud800"},
        DATA | {"replacements": None},
        DATA | {"replacements": "['<CODE>', '0007']"},
        DATA | {"replacements": {MARKER: VALUE}},
        DATA | {"replacements": []},
        DATA | {"replacements": [MARKER]},
        DATA | {"replacements": [MARKER, "0007", _PRIVATE]},
        DATA | {"replacements": [[MARKER, "0007"], _PRIVATE]},
        DATA | {"replacements": [MARKER, 7]},
        DATA | {"replacements": [7, VALUE]},
        DATA | {"replacements": [" \n\t", VALUE]},
        DATA | {"replacements": [[MARKER, VALUE], [MARKER, _PRIVATE]]},
        DATA | {"replacements": ["\ud800", VALUE]},
        DATA | {"replacements": [MARKER, "\ud800"]},
        DATA | {"entity_id": _PRIVATE},
        DATA | {_PRIVATE: "mock-private-field-value"},
        DATA | {123: _PRIVATE},
    ],
)
async def test_replacement_rejects_invalid_inputs_before_any_request(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    caplog: pytest.LogCaptureFixture,
    data: dict[Any, Any],
) -> None:
    """Raise fixed validation even with debug enabled at the HA registry."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError, match="No update submitted") as exc:
        await call_replacement(hass, data)
    assert_sanitized(exc.value)
    assert f"Invalid data for service call {DOMAIN}.{SERVICE}" not in caplog.text
    assert _PRIVATE not in caplog.text + str(exc.value)
    assert "mock-private-field-value" not in caplog.text + str(exc.value)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-003, FR-012: replacement registration is absent",
    strict=True,
)
async def test_replacement_registers_as_no_response(
    hass: HomeAssistant, loaded_config_entry_factory: LoadEntry
) -> None:
    """Never advertise a service response for a text update."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    declared = hass.services.async_services_for_domain(DOMAIN)[SERVICE]
    assert declared.supports_response is SupportsResponse.NONE


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-003, FR-012: no-response privacy gate is absent",
    strict=True,
)
async def test_replacement_rejects_response_requests_without_http(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
) -> None:
    """Refuse a response request before exposing any provider or caller data."""
    await loaded_config_entry_factory(hass)
    require_replacement(hass)
    before = len(respx_router.calls)
    with pytest.raises(ServiceValidationError) as exc:
        await call_replacement(hass, DATA, return_response=True)
    assert_sanitized(exc.value)
    assert len(respx_router.calls) == before


@pytest.mark.xfail(
    raises=KeyError,
    reason="T018 / spec 007 FR-004, FR-013: localized explicit editing help is absent",
    strict=True,
)
def test_explicit_replacement_help_declares_native_input_and_trace_warning() -> None:
    """Provide exact fields, a native object selector and safe usage in all help."""
    services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
    fields = services[SERVICE]["fields"]
    assert fields["reservation_uuid"]["required"] is True
    assert fields["replacements"]["required"] is True
    assert "object" in fields["replacements"]["selector"]
    for filename in ("services.yaml", "strings.json", "translations/en.json"):
        path = INTEGRATION / filename
        if filename.endswith(".json"):
            entry = json.loads(path.read_text())["services"][SERVICE]
        else:
            entry = services[SERVICE]
        assert "trace" in entry["description"].lower()
        assert (
            "lookup" in entry["fields"]["scheduled_message_id"]["description"].lower()
        )


@pytest.mark.xfail(
    raises=AssertionError,
    reason="T018 / spec 007 FR-013: replacement README heading is absent",
    strict=True,
)
def test_readme_has_dedicated_explicit_replacement_help() -> None:
    """Describe the public action in its own section without delivery promises."""
    readme = (INTEGRATION.parents[1] / "README.md").read_text()
    heading = f"### `{DOMAIN}.{SERVICE}`"
    assert heading in readme
    section = readme.split(heading, 1)[1].split("\n### ", 1)[0]
    assert all(
        word in section for word in ("scheduled_message_id", "replacements", "trace")
    )
