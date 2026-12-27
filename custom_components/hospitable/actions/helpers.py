# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Target resolution shared by every Hospitable service (FR-008, FR-044).

Adapted from, not copied from, the Hostaway reference: that integration
keeps per-entry state on ``hass.data[DOMAIN]``, while this one uses
``entry.runtime_data``. Resolution therefore enumerates LOADED config
entries for the domain.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.httpx_client import get_async_client

from custom_components.hospitable.actions.property_targets import (
    resolve_property_target,
)
from custom_components.hospitable.actions.schemas import (
    ATTR_ENTITY_ID,
    ATTR_RESERVATION_UUID,
    is_reservation_uuid,
)
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.client import HospitableApiClient
from custom_components.hospitable.api.scheduled_messages import ScheduleCooldown
from custom_components.hospitable.api.write_client import HospitableWriteClient
from custom_components.hospitable.const import (
    CONF_ACCOUNT_NAMESPACE,
    CONF_GUEST_CONTACT_DETAILS,
    CONF_TOKEN,
    DEFAULT_GUEST_CONTACT_DETAILS,
    DOMAIN,
)
from custom_components.hospitable.entity import build_unique_id

# The reservation UUID is published on reservation sensors under this
# attribute. contracts/services.md and D-10 name it ``reservation_uuid``;
# the shipped attribute is ``reservation_id`` (sensor/reservation.py:51).
RESERVATION_ATTRIBUTE = "reservation_id"


def _scheduled_sensor(hass: HomeAssistant, entry: ConfigEntry, target: object) -> str:
    """Require the selected account's registered reservation-status sensor."""
    sensor_error = "Select a registered Hospitable reservation-status sensor."
    registered = (
        er.async_get(hass).async_get(target) if isinstance(target, str) else None
    )
    if (
        registered is None
        or registered.domain != "sensor"
        or registered.platform != DOMAIN
    ):
        raise ServiceValidationError(sensor_error)
    if registered.config_entry_id != entry.entry_id:
        raise ServiceValidationError(
            "This sensor belongs to a different Hospitable account."
        )
    namespace = entry.data.get(CONF_ACCOUNT_NAMESPACE)
    if not isinstance(namespace, str) or not namespace:
        raise ServiceValidationError(sensor_error)
    kind = "reservation_status"
    unique_id = registered.unique_id
    property_id = unique_id.removeprefix(f"{namespace}_").removesuffix(f"_{kind}")
    if not property_id or unique_id != build_unique_id(namespace, property_id, kind):
        raise ServiceValidationError(sensor_error)
    return registered.entity_id


def resolve_scheduled_reservation_uuid(
    hass: HomeAssistant, entry: ConfigEntry, data: Mapping[str, object]
) -> str:
    """Resolve exactly one UUID or a live reservation-status sensor for this entry."""
    if (ATTR_RESERVATION_UUID in data) == (ATTR_ENTITY_ID in data):
        raise ServiceValidationError(
            "Give exactly one of reservation_uuid or entity_id."
        )
    if ATTR_RESERVATION_UUID in data:
        identifier = data[ATTR_RESERVATION_UUID]
        if not is_reservation_uuid(identifier):
            raise ServiceValidationError("reservation_uuid must be a reservation UUID.")
        return identifier

    entity_id = data[ATTR_ENTITY_ID]
    state = hass.states.get(_scheduled_sensor(hass, entry, entity_id))
    identifier = (
        state.attributes.get(RESERVATION_ATTRIBUTE)
        if state and state.state not in {STATE_UNAVAILABLE, STATE_UNKNOWN}
        else None
    )
    if not is_reservation_uuid(identifier):
        raise ServiceValidationError(
            "The sensor must currently report a reservation UUID."
        )
    return identifier


def loaded_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return every loaded Hospitable config entry.

    Args:
        hass: Home Assistant instance.

    Returns:
        The loaded entries, in registry order.
    """
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def resolve_config_entry(
    hass: HomeAssistant, config_entry_id: str | None, *, for_update: bool = False
) -> ConfigEntry:
    """Select the Hospitable account a service call acts on.

    Args:
        hass: Home Assistant instance.
        config_entry_id: Explicitly requested entry id, if any.
        for_update: State that no update was submitted on selection failures.

    Returns:
        The selected config entry.

    Raises:
        ServiceValidationError: No entry is loaded, the requested entry
            is unknown or not loaded, or the choice is ambiguous.
    """
    entries = loaded_entries(hass)
    prefix = "No update submitted. " if for_update else ""
    if config_entry_id is not None:
        for entry in entries:
            if entry.entry_id == config_entry_id:
                return entry
        raise ServiceValidationError(
            f"{prefix}No loaded Hospitable account matches the selection. "
            "Check the entry is set up and enabled."
        )
    if not entries:
        raise ServiceValidationError(
            f"{prefix}No Hospitable account is loaded. Set up the integration first."
        )
    if len(entries) > 1:
        raise ServiceValidationError(
            f"{prefix}Several Hospitable accounts are loaded, so config_entry_id is "
            "required to say which one to use."
        )
    return entries[0]


_UNAVAILABLE_UPDATE = (
    "No update submitted. The selected Hospitable account is unavailable. "
    "Check that it is loaded and try again."
)


@dataclass(frozen=True, slots=True)
class BoundScheduleUpdate:
    """An action-only client tied to a single load of the selected account."""

    hass: HomeAssistant = field(repr=False)
    entry: ConfigEntry = field(repr=False)
    runtime: dict[str, Any] = field(repr=False)
    client: HospitableWriteClient = field(repr=False)

    def is_current(self) -> bool:
        """Return whether the exact selected entry and runtime are still usable."""
        return (
            self.entry.state is ConfigEntryState.LOADED
            and self.hass.config_entries.async_get_entry(self.entry.entry_id)
            is self.entry
            and getattr(self.entry, "runtime_data", None) is self.runtime
        )

    def admit(self) -> None:
        """Refuse dispatch against an entry that was unloaded or replaced."""
        if not self.is_current():
            raise ServiceValidationError(_UNAVAILABLE_UPDATE)


def bind_schedule_update(
    hass: HomeAssistant, config_entry_id: str | None
) -> BoundScheduleUpdate:
    """Use only the selected loaded runtime; never reconstruct it or fall back."""
    entry = resolve_config_entry(hass, config_entry_id, for_update=True)
    runtime = getattr(entry, "runtime_data", None)
    if not isinstance(runtime, dict):
        raise ServiceValidationError(_UNAVAILABLE_UPDATE)
    provider = runtime.get("token_provider")
    cooldown = runtime.get("schedule_cooldown")
    if not isinstance(provider, StaticTokenProvider) or not isinstance(
        cooldown, ScheduleCooldown
    ):
        raise ServiceValidationError(_UNAVAILABLE_UPDATE)
    return BoundScheduleUpdate(
        hass,
        entry,
        runtime,
        HospitableWriteClient(
            provider,
            get_async_client(hass),
            schedule_executor=hass.async_add_executor_job,
            schedule_cooldown=cooldown,
        ),
    )


def resolve_reservation_uuid(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    reservation_uuid: str | None,
    entity_id: str | None,
) -> str:
    """Resolve the reservation a service call targets.

    Args:
        hass: Home Assistant instance.
        entry: The selected config entry.
        reservation_uuid: A directly supplied reservation UUID.
        entity_id: An entity that carries a reservation UUID.

    Returns:
        The target reservation UUID.

    Raises:
        ServiceValidationError: Neither or both targets were given, the
            entity does not belong to this integration or account, or it
            carries no reservation.
    """
    if (reservation_uuid is None) == (entity_id is None):
        raise ServiceValidationError(
            "Give exactly one of reservation_uuid or entity_id to say which "
            "reservation to act on."
        )
    if reservation_uuid is not None:
        return reservation_uuid
    registry = er.async_get(hass)
    registry_entry = registry.async_get(str(entity_id))
    if registry_entry is None or registry_entry.platform != DOMAIN:
        raise ServiceValidationError(
            f"Entity {entity_id} is not a Hospitable entity, so it cannot "
            "identify a reservation."
        )
    if registry_entry.config_entry_id != entry.entry_id:
        raise ServiceValidationError(
            f"Entity {entity_id} belongs to a different Hospitable account "
            "than the one selected for this call."
        )
    state = hass.states.get(str(entity_id))
    resolved = state.attributes.get(RESERVATION_ATTRIBUTE) if state else None
    if not resolved:
        raise ServiceValidationError(
            f"Entity {entity_id} is not currently reporting a reservation."
        )
    return str(resolved)


def cached_reservation(entry: ConfigEntry, reservation_uuid: str) -> Any | None:
    """Return a reservation from the entry's coordinator cache.

    Args:
        entry: The selected config entry.
        reservation_uuid: Reservation UUID to look for.

    Returns:
        The cached reservation model, or None when not cached.
    """
    runtime = getattr(entry, "runtime_data", None)
    if not isinstance(runtime, dict):
        return None
    coordinators = runtime.get("coordinators")
    if not isinstance(coordinators, dict):
        return None
    coordinator = coordinators.get("reservations")
    for reservation in getattr(coordinator, "data", None) or []:
        if getattr(reservation, "reservation_id", None) == reservation_uuid:
            return reservation
    return None


def guest_contact_enabled(entry: ConfigEntry) -> bool:
    """Return whether the guest-contact opt-in is on for this account.

    Args:
        entry: The config entry serving the call.

    Returns:
        True when contact details may be released to a caller.
    """
    return bool(
        entry.options.get(CONF_GUEST_CONTACT_DETAILS, DEFAULT_GUEST_CONTACT_DETAILS)
    )


def read_client(hass: HomeAssistant, entry: ConfigEntry) -> HospitableApiClient:
    """Return the GET-only client the read services use.

    Reusing the entry's own client is the point: it is the base
    ``HospitableApiClient``, which has no ``_post``, so a read service
    physically cannot write. Constructing a fresh one when runtime data
    is unexpectedly absent keeps that same GET-only type.

    Args:
        hass: Home Assistant instance.
        entry: The config entry serving the call.

    Returns:
        A GET-only API client bound to this account's token.
    """
    runtime = getattr(entry, "runtime_data", None)
    if isinstance(runtime, dict):
        client = runtime.get("client")
        if isinstance(client, HospitableApiClient):
            return client
    return HospitableApiClient(
        StaticTokenProvider(str(entry.data[CONF_TOKEN])),
        get_async_client(hass),
        schedule_executor=hass.async_add_executor_job,
    )


def known_property_ids(entry: ConfigEntry) -> set[str]:
    """Return the property identifiers this account is known to hold.

    Args:
        entry: The config entry serving the call.

    Returns:
        Known property identifiers, empty when runtime data is absent.
    """
    runtime = getattr(entry, "runtime_data", None)
    if not isinstance(runtime, dict):
        return set()
    known = runtime.get("known_property_ids") or []
    selected = runtime.get("selected_property_ids") or []
    return {str(item) for item in [*known, *selected]}


def resolve_property_id(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    property_id: str | None,
    target: dict[str, Any] | None,
) -> str:
    """Resolve the property a service call targets (FR-019).

    Accepts an explicit ``property_id``, a device/entity target, or
    both. When both are supplied and they agree, the call proceeds.
    When they disagree, a ``ServiceValidationError`` is raised
    (FR-017). When neither is supplied, a ``ServiceValidationError``
    is raised (FR-018).

    Args:
        hass: Home Assistant instance.
        entry: The selected config entry.
        property_id: A directly supplied property ID.
        target: Target dict with optional ``entity_id`` and
            ``device_id`` lists, as merged by HA from the service
            call target.

    Returns:
        The resolved property ID.

    Raises:
        ServiceValidationError: The inputs conflict, neither is
            supplied, or the target cannot be resolved.
    """
    target_property_id = resolve_property_target(hass, entry, target or {})

    if property_id is not None and target_property_id is not None:
        if property_id != target_property_id:
            raise ServiceValidationError(
                f"The property_id '{property_id}' and the "
                f"target device resolve to different "
                f"properties ('{target_property_id}'). "
                "Remove one or correct the mismatch."
            )
        return property_id

    if property_id is not None:
        return property_id

    if target_property_id is not None:
        return target_property_id

    raise ServiceValidationError(
        "Provide a property_id or select a Hospitable device or entity as target."
    )
