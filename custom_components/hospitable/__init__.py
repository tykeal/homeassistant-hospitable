# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Home Assistant setup for the Hospitable integration."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.httpx_client import get_async_client

from custom_components.hospitable.actions import (
    async_setup_services,
    async_unload_services,
)
from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.client import HospitableApiClient
from custom_components.hospitable.api.scheduled_messages import ScheduleCooldown
from custom_components.hospitable.const import (
    CONF_ACCOUNT_NAMESPACE,
    CONF_AWAITING_HOST_REPLY,
    CONF_LOOKAHEAD_DAYS,
    CONF_LOOKBACK_DAYS,
    CONF_POLL_TASKS,
    CONF_PROPERTY_INTERVAL,
    CONF_RESERVATION_INTERVAL,
    CONF_SELECTED_PROPERTIES,
    CONF_TASK_INTERVAL,
    CONF_TASK_WINDOW_DAYS,
    CONF_TOKEN,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEFAULT_AWAITING_HOST_REPLY,
    DEFAULT_POLL_TASKS,
    DEFAULT_TASK_WINDOW_DAYS,
    POLL_TASKS_MINOR_VERSION,
    VERSION,
)
from custom_components.hospitable.const import (
    PLATFORMS as PLATFORMS,
)
from custom_components.hospitable.coordinator import (
    HospitableCalendarCoordinator,
    HospitablePropertiesCoordinator,
    HospitableReservationsCoordinator,
)
from custom_components.hospitable.coordinator_messages import (
    MessagePresenceFetcher,
)
from custom_components.hospitable.coordinator_tasks import HospitableTasksCoordinator
from custom_components.hospitable.entity import (
    build_device_identifier,
    parse_device_identifier,
)
from custom_components.hospitable.services.window import (
    LOOKAHEAD_DEFAULT,
    LOOKBACK_DEFAULT,
)
from custom_components.hospitable.token_expiry import (
    async_delete_token_issue,
    async_track_token_expiry,
)


async def _async_update_options(hass: Any, entry: Any) -> None:
    """Reload an entry after options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _known_property_ids(
    registry: dr.DeviceRegistry, entry_id: str, account_namespace: str
) -> set[str]:
    """Return property ids that already have a device for this entry.

    A deselected property keeps its device (and entities) so its history
    survives; discovering those ids lets the sensor platform recreate the
    entities as unavailable rather than deleting them (FR-018, FR-055).
    """
    known: set[str] = set()
    for device in dr.async_entries_for_config_entry(registry, entry_id):
        for identifier in device.identifiers:
            property_id = parse_device_identifier(identifier, account_namespace)
            if property_id is not None:
                known.add(property_id)
    return known


async def _async_setup_booking_coordinators(
    hass: Any, entry: Any, client: HospitableApiClient, selected: list[str]
) -> dict[str, Any]:
    """Start the reservation, calendar and optional task read coordinators."""
    # Built only when the user opted in. With the option off there is no
    # fetcher, so the message endpoint cannot be reached at all rather
    # than merely being unused (FR-038, FR-038a).
    message_fetcher = (
        MessagePresenceFetcher(
            client,
            token=entry.data[CONF_TOKEN],
            property_ids=list(selected),
        )
        if entry.options.get(CONF_AWAITING_HOST_REPLY, DEFAULT_AWAITING_HOST_REPLY)
        else None
    )
    reservations_coordinator = HospitableReservationsCoordinator(
        hass,
        client,
        property_ids=list(selected),
        message_fetcher=message_fetcher,
        lookback_days=entry.options.get(CONF_LOOKBACK_DAYS, LOOKBACK_DEFAULT),
        lookahead_days=entry.options.get(CONF_LOOKAHEAD_DAYS, LOOKAHEAD_DEFAULT),
        config_entry=entry,
        interval_minutes=entry.options.get(CONF_RESERVATION_INTERVAL),
    )
    await reservations_coordinator.async_config_entry_first_refresh()

    calendar_coordinator = HospitableCalendarCoordinator(
        hass,
        client,
        property_ids=list(selected),
        lookahead_days=entry.options.get(CONF_LOOKAHEAD_DAYS, LOOKAHEAD_DEFAULT),
        config_entry=entry,
        interval_minutes=entry.options.get(CONF_PROPERTY_INTERVAL),
    )
    # Calendar data is supplementary, so a total failure must not block
    # the whole entry: refresh without raising ConfigEntryNotReady. Its
    # entities report unavailable until the next successful poll (FR-061).
    await calendar_coordinator.async_refresh()

    coordinators: dict[str, Any] = {
        "reservations": reservations_coordinator,
        "calendar": calendar_coordinator,
    }
    # Opt-in: with the option off there is no coordinator, so /tasks is
    # never requested (spec 002 FR-030 amendment, 2026-11-09).
    if entry.options.get(CONF_POLL_TASKS, DEFAULT_POLL_TASKS):
        tasks_coordinator = HospitableTasksCoordinator(
            hass,
            client,
            property_ids=list(selected),
            window_days=entry.options.get(
                CONF_TASK_WINDOW_DAYS, DEFAULT_TASK_WINDOW_DAYS
            ),
            config_entry=entry,
            interval_minutes=entry.options.get(CONF_TASK_INTERVAL),
        )
        # Task data is supplementary in the same way calendar data is, so
        # a task outage must not block the whole entry from loading. Its
        # entities report unavailable until the next successful poll.
        await tasks_coordinator.async_refresh()
        coordinators["tasks"] = tasks_coordinator
    return coordinators


async def async_setup_entry(hass: Any, entry: Any) -> bool:
    """Set up one Hospitable config entry and forward the sensor platform."""
    # Checked before the first poll so an already expired token is
    # named in its own repair issue even when setup then fails with an
    # auth error (spec 001 OQ-007).
    async_track_token_expiry(hass, entry)
    token_provider = StaticTokenProvider(entry.data[CONF_TOKEN])
    client = HospitableApiClient(
        token_provider,
        get_async_client(hass),
        schedule_executor=hass.async_add_executor_job,
    )
    properties_coordinator = HospitablePropertiesCoordinator(
        hass,
        client,
        config_entry=entry,
        interval_minutes=entry.options.get(CONF_PROPERTY_INTERVAL),
    )
    await properties_coordinator.async_config_entry_first_refresh()

    account_namespace = entry.data[CONF_ACCOUNT_NAMESPACE]
    selected_properties = set(entry.options.get(CONF_SELECTED_PROPERTIES, []))
    properties = properties_coordinator.data or {}
    selected = sorted(selected_properties or set(properties))
    registry = dr.async_get(hass)
    known = sorted(
        set(selected) | _known_property_ids(registry, entry.entry_id, account_namespace)
    )
    coordinators: dict[str, Any] = {"properties": properties_coordinator}
    coordinators.update(
        await _async_setup_booking_coordinators(hass, entry, client, selected)
    )
    for property_id in known:
        property_model = properties.get(property_id)
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={build_device_identifier(account_namespace, property_id)},
            manufacturer="Hospitable",
            name=property_model.name if property_model is not None else property_id,
        )

    remove_listener = entry.add_update_listener(_async_update_options)
    entry.runtime_data = {
        "client": client,
        "token_provider": token_provider,
        "schedule_cooldown": ScheduleCooldown(),
        "coordinators": coordinators,
        "selected_property_ids": selected,
        "known_property_ids": known,
        "listeners": [remove_listener],
    }

    async_setup_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: Any, entry: Any) -> bool:
    """Unload one Hospitable config entry and runtime data."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    runtime_data = getattr(entry, "runtime_data", None)
    if isinstance(runtime_data, dict):
        for remove_listener in runtime_data.get("listeners", []):
            remove_listener()
    entry.runtime_data = None
    async_unload_services(hass, unloading_entry_id=entry.entry_id)
    return bool(unload_ok)


async def async_remove_entry(hass: Any, entry: Any) -> None:
    """Drop the token expiry issue of a deleted entry.

    Unloading keeps the issue on purpose: the stored token still
    expires whether or not the entry is loaded, and the next setup
    re-evaluates it. Only deletion makes the warning meaningless.
    """
    async_delete_token_issue(hass, entry.entry_id)


async def async_migrate_entry(hass: Any, entry: Any) -> bool:
    """Migrate entries while preserving frozen unique identifiers.

    Minor 1 to 2 adds the task-polling opt-in. Entries created before it
    existed always polled tasks, so they are migrated with polling ON to
    keep their task sensors across the upgrade; only new entries start
    with it off.

    Args:
        hass: The Home Assistant instance.
        entry: The config entry to migrate.

    Returns:
        ``False`` for an entry from a newer major version, which this
        code cannot read; ``True`` otherwise.
    """
    if entry.version > CONFIG_ENTRY_VERSION:
        return False
    if entry.version == 1 and entry.minor_version < POLL_TASKS_MINOR_VERSION:
        hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_POLL_TASKS: entry.options.get(CONF_POLL_TASKS, True),
            },
            minor_version=POLL_TASKS_MINOR_VERSION,
        )
    return True


__all__ = ["CONFIG_ENTRY_MINOR_VERSION", "CONFIG_ENTRY_VERSION", "PLATFORMS", "VERSION"]
