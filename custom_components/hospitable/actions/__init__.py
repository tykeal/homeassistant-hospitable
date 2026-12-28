# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Table-driven service registration for Hospitable (FR-005, FR-006).

Services are global to the domain, not per config entry, so registration
is idempotent and removal waits for the LAST loaded entry to unload.

Adapted from the Hostaway reference. Its unload guard reads
``if not hass.data.get(DOMAIN)``; this integration keeps per-entry state
on ``entry.runtime_data``, so the guard counts loaded config entries
instead.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, NamedTuple

import probatio as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)

from custom_components.hospitable.actions import (
    replace_scheduled_message_placeholders as placeholder_action,
)
from custom_components.hospitable.actions.edit_scheduled_message import (
    async_handle_edit_scheduled_message,
)
from custom_components.hospitable.actions.find_reservation import (
    async_handle_find_reservation,
)
from custom_components.hospitable.actions.get_messages import (
    async_handle_get_messages,
)
from custom_components.hospitable.actions.get_property_info import (
    async_handle_get_property_info,
)
from custom_components.hospitable.actions.get_reservations import (
    async_handle_get_reservations,
)
from custom_components.hospitable.actions.get_scheduled_messages import (
    async_handle_get_scheduled_messages,
)
from custom_components.hospitable.actions.helpers import loaded_entries
from custom_components.hospitable.actions.list_properties import (
    async_handle_list_properties,
)
from custom_components.hospitable.actions.reschedule_scheduled_message import (
    async_handle_reschedule_scheduled_message,
)
from custom_components.hospitable.actions.schemas import (
    EDIT_SCHEDULED_MESSAGE_SCHEMA,
    FIND_RESERVATION_SCHEMA,
    GET_MESSAGES_SCHEMA,
    GET_PROPERTY_INFO_SCHEMA,
    GET_RESERVATIONS_SCHEMA,
    GET_SCHEDULED_MESSAGES_SCHEMA,
    LIST_PROPERTIES_SCHEMA,
    REPLACE_SCHEDULED_MESSAGE_PLACEHOLDERS_SCHEMA,
    RESCHEDULE_SCHEDULED_MESSAGE_SCHEMA,
    SEND_MESSAGE_SCHEMA,
)
from custom_components.hospitable.actions.send_message import (
    async_handle_send_message,
)
from custom_components.hospitable.const import DOMAIN

ServiceHandler = Callable[
    [HomeAssistant, ServiceCall], Coroutine[Any, Any, ServiceResponse | None]
]

SERVICE_SEND_MESSAGE = "send_message"
SERVICE_GET_MESSAGES = "get_messages"
SERVICE_GET_SCHEDULED_MESSAGES = "get_scheduled_messages"
SERVICE_EDIT_SCHEDULED_MESSAGE = "edit_scheduled_message"
SERVICE_RESCHEDULE_SCHEDULED_MESSAGE = "reschedule_scheduled_message"
SERVICE_REPLACE_SCHEDULED_MESSAGE_PLACEHOLDERS = (
    "replace_scheduled_message_placeholders"
)
SERVICE_FIND_RESERVATION = "find_reservation"
SERVICE_GET_RESERVATIONS = "get_reservations"
SERVICE_GET_PROPERTY_INFO = "get_property_info"
SERVICE_LIST_PROPERTIES = "list_properties"


class ServiceDefinition(NamedTuple):
    """One row of the service registration table."""

    name: str
    schema: vol.Schema
    handler: ServiceHandler
    supports_response: SupportsResponse


SERVICE_DEFINITIONS: tuple[ServiceDefinition, ...] = (
    ServiceDefinition(
        name=SERVICE_SEND_MESSAGE,
        schema=SEND_MESSAGE_SCHEMA,
        handler=async_handle_send_message,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_GET_MESSAGES,
        schema=GET_MESSAGES_SCHEMA,
        handler=async_handle_get_messages,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_GET_SCHEDULED_MESSAGES,
        schema=GET_SCHEDULED_MESSAGES_SCHEMA,
        handler=async_handle_get_scheduled_messages,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_EDIT_SCHEDULED_MESSAGE,
        schema=EDIT_SCHEDULED_MESSAGE_SCHEMA,
        handler=async_handle_edit_scheduled_message,
        supports_response=SupportsResponse.NONE,
    ),
    ServiceDefinition(
        name=SERVICE_RESCHEDULE_SCHEDULED_MESSAGE,
        schema=RESCHEDULE_SCHEDULED_MESSAGE_SCHEMA,
        handler=async_handle_reschedule_scheduled_message,
        supports_response=SupportsResponse.NONE,
    ),
    ServiceDefinition(
        name=SERVICE_REPLACE_SCHEDULED_MESSAGE_PLACEHOLDERS,
        schema=REPLACE_SCHEDULED_MESSAGE_PLACEHOLDERS_SCHEMA,
        handler=placeholder_action.async_handle_replace_scheduled_message_placeholders,
        supports_response=SupportsResponse.NONE,
    ),
    ServiceDefinition(
        name=SERVICE_FIND_RESERVATION,
        schema=FIND_RESERVATION_SCHEMA,
        handler=async_handle_find_reservation,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_GET_RESERVATIONS,
        schema=GET_RESERVATIONS_SCHEMA,
        handler=async_handle_get_reservations,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_GET_PROPERTY_INFO,
        schema=GET_PROPERTY_INFO_SCHEMA,
        handler=async_handle_get_property_info,
        supports_response=SupportsResponse.ONLY,
    ),
    ServiceDefinition(
        name=SERVICE_LIST_PROPERTIES,
        schema=LIST_PROPERTIES_SCHEMA,
        handler=async_handle_list_properties,
        supports_response=SupportsResponse.ONLY,
    ),
)


BoundHandler = Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse | None]]


def _bind(handler: ServiceHandler) -> BoundHandler:
    """Adapt a handler to the signature the service registry expects.

    Args:
        handler: Handler taking Home Assistant and the call.

    Returns:
        A callable taking only the call.
    """

    async def _run(call: ServiceCall) -> ServiceResponse | None:
        """Invoke the bound handler.

        Args:
            call: The service call.

        Returns:
            The handler's response.
        """
        return await handler(call.hass, call)

    return _run


def async_setup_services(hass: HomeAssistant) -> None:
    """Register every declared service, skipping those already present.

    Args:
        hass: Home Assistant instance.
    """
    for definition in SERVICE_DEFINITIONS:
        if hass.services.has_service(DOMAIN, definition.name):
            continue
        hass.services.async_register(
            DOMAIN,
            definition.name,
            _bind(definition.handler),
            schema=definition.schema,
            supports_response=definition.supports_response,
        )


def async_unload_services(hass: HomeAssistant, *, unloading_entry_id: str) -> None:
    """Remove services once no other entry is still loaded.

    The entry being unloaded is still reported as loaded at the time
    ``async_unload_entry`` runs, so it is excluded explicitly.

    Args:
        hass: Home Assistant instance.
        unloading_entry_id: Entry id currently being unloaded.
    """
    remaining = [
        entry for entry in loaded_entries(hass) if entry.entry_id != unloading_entry_id
    ]
    if remaining:
        return
    for definition in SERVICE_DEFINITIONS:
        hass.services.async_remove(DOMAIN, definition.name)
