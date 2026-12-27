# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""On-demand time-only update of one pending Hospitable scheduled message."""

from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.hospitable.actions.helpers import bind_schedule_update
from custom_components.hospitable.actions.scheduled_message_time import (
    parse_local_minute,
    verify_schedule_time,
)
from custom_components.hospitable.actions.scheduled_message_update_errors import (
    update_error,
)
from custom_components.hospitable.actions.schemas import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_NEW_SEND_TIME,
    ATTR_RESERVATION_UUID,
    ATTR_SCHEDULED_MESSAGE_ID,
)
from custom_components.hospitable.api.exceptions import HospitableError


async def async_handle_reschedule_scheduled_message(
    hass: HomeAssistant, call: ServiceCall
) -> None:
    """Verify the reservation's schedule, then submit only the new local minute."""
    selected = bind_schedule_update(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    identifier = call.data[ATTR_SCHEDULED_MESSAGE_ID]
    wire_minute = call.data[ATTR_NEW_SEND_TIME]
    minute = parse_local_minute(wire_minute)
    preflight_failure = None
    try:
        rows = await selected.client.get_schedule_for_update(
            call.data[ATTR_RESERVATION_UUID], admit=selected.admit
        )
    except HospitableError as error:
        preflight_failure = update_error(error, selected, preflight=True)
        rows = ()
    if preflight_failure is not None:
        raise preflight_failure

    verified = await hass.async_add_executor_job(
        verify_schedule_time, rows, identifier, minute
    )

    def admit() -> None:
        """Never PATCH once either instant or the selected load is stale."""
        selected.admit()
        verified.admit()

    admit()
    try:
        await selected.client.reschedule_scheduled_message(
            identifier,
            wire_minute,
            verified_zone=verified.zone,
            requested_utc=verified.requested_utc,
            admit=admit,
        )
    except HospitableError as error:
        failure = update_error(error, selected)
    else:
        return
    raise failure
