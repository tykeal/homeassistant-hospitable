# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Run the documented placeholder examples through native Home Assistant scripts."""

import json
import re
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
import respx
import yaml
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.script import Script, async_validate_actions_config

from custom_components.hospitable.api.const import BASE_URL
from tests.actions.conftest import (
    SECOND_ACCOUNT_NAMESPACE,
    SECOND_TOKEN,
    SYNTHETIC_TOKEN,
)
from tests.actions.test_get_scheduled_messages import LoadEntry
from tests.actions.test_placeholder_explicit_replacement import ROW, provider_calls

_CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "specs/007-scheduled-message-placeholders"
    / "contracts/scheduled-message-placeholders.md"
)
_UUID = "11111111-2222-4333-8444-555555555555"
_GET = f"{BASE_URL}/reservations/{_UUID}/scheduled-messages"
_INSTANT = "2099-01-15T11:00:00.00000001-05:00"


def _example(index: int) -> Any:
    """Load the unchanged wire-facing YAML examples from the action contract."""
    blocks = re.findall(r"```yaml\n(.*?)```", _CONTRACT.read_text(), flags=re.S)
    return yaml.safe_load(blocks[index])


@pytest.mark.parametrize("index", [0, 1])
async def test_both_documented_yaml_pairs_run_through_ha(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    index: int,
) -> None:
    """Preserve the scheduled instant, neighbors, and untouched template fields."""
    await loaded_config_entry_factory(hass)
    action = _example(index)
    data = action["data"]
    assert data["reservation_uuid"] == _UUID
    target_id = "mock-scheduled-message"
    original = ROW | {
        "id": target_id,
        "scheduled_for": _INSTANT,
        "message": "Hi <ITEM>" + ("<EXTRA>" if index else ""),
        "template": "synthetic template",
    }
    neighbor = original | {
        "id": "neighbor",
        "message": "Neighbor <ITEM>",
        "failed": bool(index),
    }
    rows = [original.copy(), neighbor.copy()]
    respx_router.get(_GET).respond(200, json={"data": rows})
    patch_url = f"{BASE_URL}/scheduled-messages/{target_id}"

    def update(request: httpx.Request) -> httpx.Response:
        """Model the provider preserving every field not present in the PATCH."""
        change = json.loads(request.content)
        assert change == {"message": "Hi " + ("sample" if index else "000_SAMPLE")}
        rows[0].update(change)
        return httpx.Response(200, json={"data": rows[0]})

    respx_router.patch(patch_url).mock(side_effect=update)
    sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA([action]))
    result = await Script(hass, sequence, "Synthetic YAML", "script").async_run(
        context=Context()
    )
    assert result is not None and result.service_response is None
    assert rows[0]["scheduled_for"] == _INSTANT
    assert rows[0]["template"] == original["template"]
    assert rows[1] == neighbor
    assert provider_calls(respx_router) == [
        ("GET", httpx.URL(_GET).raw_path.decode(), f"Bearer {SYNTHETIC_TOKEN}"),
        ("PATCH", httpx.URL(patch_url).raw_path.decode(), f"Bearer {SYNTHETIC_TOKEN}"),
    ]
    assert [
        call.request.method
        for call in respx_router.calls
        if call.request.method != "GET"
    ] == ["PATCH"]


@pytest.mark.parametrize(
    "pair_expression",
    ['["<ITEM>", "0007"]', '[["<ITEM>", "0007"]]', '(("<ITEM>", "0007"),)'],
)
async def test_native_script_composes_metadata_only_lookup_and_exact_edit(
    hass: HomeAssistant,
    loaded_config_entry_factory: LoadEntry,
    respx_router: respx.Router,
    pair_expression: str,
) -> None:
    """Keep numeric-looking ID and text leaves intact across native templating."""
    await loaded_config_entry_factory(hass)
    account = await loaded_config_entry_factory(
        hass, account=SECOND_ACCOUNT_NAMESPACE, token=SECOND_TOKEN
    )
    identifier = "0009"
    original = ROW | {
        "id": identifier,
        "scheduled_for": _INSTANT,
        "message": "Hi <ITEM>",
        "template": "synthetic-original-template",
    }
    neighbor = original | {"id": "neighbor", "failed": True, "message": "Keep <ITEM>"}
    rows = [original.copy(), neighbor.copy()]
    get = respx_router.get(_GET).respond(200, json={"data": rows})
    patch_url = f"{BASE_URL}/scheduled-messages/{identifier}"

    def update(request: httpx.Request) -> httpx.Response:
        """Require native text and confirm the same instant at another offset."""
        assert get.call_count == 2
        change = json.loads(request.content)
        assert change == {"message": "Hi 0007"}
        rows[0].update(change)
        return httpx.Response(
            200,
            json={
                "data": rows[0] | {"scheduled_for": "2099-01-15T16:00:00.000000010Z"}
            },
        )

    respx_router.patch(patch_url).mock(side_effect=update)
    raw = _example(2)
    raw[0]["data"]["config_entry_id"] = account.entry_id
    step = raw[1]["then"][0]
    template = step["data"].replace(
        '"replacements": [["<ITEM>", "000_SAMPLE"]]',
        f'"config_entry_id": "{account.entry_id}", "replacements": {pair_expression}',
    )
    step["data"] = template
    sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(raw))
    result = await Script(hass, sequence, "Synthetic native data", "script").async_run(
        context=Context()
    )
    assert result is not None and result.service_response is None
    assert result.variables["schedule"] == {
        "reservation_uuid": _UUID,
        "found": True,
        "messages": [
            {"id": identifier, "scheduled_send_time": "2099-01-15T11:00:00-05:00"}
        ],
    }
    assert rows == [original | {"message": "Hi 0007"}, neighbor]
    assert provider_calls(respx_router) == [
        ("GET", httpx.URL(_GET).raw_path.decode(), f"Bearer {SECOND_TOKEN}"),
        ("GET", httpx.URL(_GET).raw_path.decode(), f"Bearer {SECOND_TOKEN}"),
        ("PATCH", httpx.URL(patch_url).raw_path.decode(), f"Bearer {SECOND_TOKEN}"),
    ]
    assert [
        call.request.method
        for call in respx_router.calls
        if call.request.method != "GET"
    ] == ["PATCH"]
