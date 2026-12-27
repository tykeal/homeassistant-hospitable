# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Resolve device and entity targets for the property lookup actions."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.hospitable.const import CONF_ACCOUNT_NAMESPACE, DOMAIN
from custom_components.hospitable.entity import parse_device_identifier


def resolve_property_target(
    hass: HomeAssistant, entry: ConfigEntry, target: dict[str, Any]
) -> str | None:
    """Resolve the first entity or device target, or None when none is supplied."""
    entity_ids = target.get("entity_id")
    device_ids = target.get("device_id")
    if not entity_ids and not device_ids:
        return None

    device_reg = dr.async_get(hass)
    if entity_ids:
        entity_id = entity_ids if isinstance(entity_ids, str) else entity_ids[0]
        device_id = _entity_device(hass, entry, entity_id)
        return _resolve_device_target(entry, device_id, device_reg)

    if isinstance(device_ids, str):
        device_ids = [device_ids]
    dev_list: list[str] = list(device_ids) if device_ids else []
    if not dev_list:
        return None
    return _resolve_device_target(entry, dev_list[0], device_reg)


def _entity_device(hass: HomeAssistant, entry: ConfigEntry, entity_id: str) -> str:
    """Return the registered device for an entity owned by the chosen account."""
    ent_entry = er.async_get(hass).async_get(entity_id)
    if ent_entry is None or ent_entry.platform != DOMAIN:
        raise ServiceValidationError(
            f"Entity {entity_id} is not a Hospitable "
            "entity, so it cannot identify a property."
        )
    if ent_entry.config_entry_id != entry.entry_id:
        raise ServiceValidationError(
            f"Entity {entity_id} belongs to a different "
            "Hospitable account than the one selected."
        )
    if ent_entry.device_id is None:
        raise ServiceValidationError(
            f"Entity {entity_id} has no device and cannot identify a property."
        )
    return ent_entry.device_id


def _resolve_device_target(
    entry: ConfigEntry, device_id: str, device_reg: dr.DeviceRegistry
) -> str:
    """Recover a property ID from the device's account-scoped identifier."""
    device_entry = device_reg.async_get(device_id)
    if device_entry is None:
        raise ServiceValidationError(f"Device {device_id} is not registered.")
    if entry.entry_id not in (device_entry.config_entries or set()):
        raise ServiceValidationError(
            f"Device {device_id} belongs to a different "
            "Hospitable account than the one selected."
        )

    namespace = str(entry.data.get(CONF_ACCOUNT_NAMESPACE, ""))
    for identifier in device_entry.identifiers:
        prop_id = parse_device_identifier(identifier, namespace)
        if prop_id is not None:
            return prop_id
    raise ServiceValidationError(
        f"Device {device_id} is not a Hospitable property device."
    )
