# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Response-only lookup of pending future schedules and optional bodies."""

from __future__ import annotations

from datetime import UTC, datetime
from math import ceil

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.exceptions import HomeAssistantError

from custom_components.hospitable.actions import response
from custom_components.hospitable.actions.helpers import (
    read_client,
    resolve_config_entry,
    resolve_scheduled_reservation_uuid,
)
from custom_components.hospitable.actions.schemas import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_INCLUDE_MESSAGE,
)
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableError,
    HospitableForbiddenError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableResponseError,
    HospitableScopeError,
)
from custom_components.hospitable.api.scheduled_messages import ScheduledMessage

_ERROR_GUIDANCE: dict[type[HospitableError], str] = {
    HospitableAuthError: (
        "Hospitable rejected the token; reauthenticate the selected account."
    ),
    HospitableScopeError: (
        "This account lacks the scope to read schedules; check its API access."
    ),
    HospitableForbiddenError: (
        "Hospitable denied access; check this account can see the reservation."
    ),
    HospitableRequestValidationError: (
        "Hospitable rejected the lookup; verify the reservation UUID and retry."
    ),
    HospitableResponseError: (
        "Hospitable did not return a complete schedule; try again later."
    ),
}
_DEFAULT_GUIDANCE = (
    "Could not retrieve scheduled messages from Hospitable; try again later."
)


def _scheduled_instant(message: ScheduledMessage) -> datetime:
    """Return the offset-aware instant used as the ascending sort key."""
    return message.scheduled_for


def _lookup_error(error: HospitableError) -> str:
    """Choose actionable text without propagating any provider detail."""
    if isinstance(error, HospitableRateLimitError):
        wait = ceil(error.retry_after or 0)
        return f"Hospitable is throttling schedule lookups; retry in {wait} seconds."
    return _ERROR_GUIDANCE.get(type(error), _DEFAULT_GUIDANCE)


async def async_handle_get_scheduled_messages(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    """Look up one schedule or surface safe guidance without retrying."""
    entry = resolve_config_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    reservation_uuid = resolve_scheduled_reservation_uuid(hass, entry, call.data)
    include_message = call.data.get(ATTR_INCLUDE_MESSAGE) is True
    cutoff = datetime.now(UTC)
    client = read_client(hass, entry)
    try:
        rows = await client.get_scheduled_messages(
            reservation_uuid, include_message=include_message
        )
    except HospitableNotFoundError:
        return response.project_scheduled_messages(reservation_uuid, None)
    except HospitableError as error:
        if isinstance(error, HospitableAuthError):
            entry.async_start_reauth(hass)
        guidance = _lookup_error(error)
    else:
        pending = sorted(
            (
                row
                for row in rows
                if not row.failed
                and row.sent_at is None
                and row.cancelled_at is None
                and row.scheduled_for > cutoff
            ),
            key=_scheduled_instant,
        )
        if include_message and any(row.message_malformed for row in pending):
            raise HomeAssistantError(
                "Hospitable returned a malformed scheduled message body; "
                "disable include_message or try again later."
            )
        return response.project_scheduled_messages(
            reservation_uuid, pending, include_message=include_message
        )
    # Raise after leaving the exception handler so the action exposes no chain.
    raise HomeAssistantError(guidance)
