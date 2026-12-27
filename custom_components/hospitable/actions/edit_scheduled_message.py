# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""On-demand edit of one pending Hospitable scheduled message."""

from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.hospitable.actions.helpers import bind_schedule_update
from custom_components.hospitable.actions.scheduled_message_update_errors import (
    update_error,
)
from custom_components.hospitable.actions.schemas import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_MESSAGE,
    ATTR_SCHEDULED_MESSAGE_ID,
)
from custom_components.hospitable.api.exceptions import HospitableError


async def async_handle_edit_scheduled_message(
    hass: HomeAssistant, call: ServiceCall
) -> None:
    """Submit only replacement text using the selected entry and return no data."""
    selected = bind_schedule_update(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    try:
        await selected.client.edit_scheduled_message(
            call.data[ATTR_SCHEDULED_MESSAGE_ID],
            call.data[ATTR_MESSAGE],
            admit=selected.admit,
        )
    except HospitableError as error:
        failure = update_error(error, selected)
    else:
        return
    raise failure
