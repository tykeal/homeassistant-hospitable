# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Translate scheduled-message outcomes without exposing provider details."""

from math import ceil

from homeassistant.exceptions import HomeAssistantError

from custom_components.hospitable.actions.helpers import BoundScheduleUpdate
from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableError,
    HospitableForbiddenError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableScheduleAdmissionError,
    HospitableScheduleIndeterminateError,
    HospitableScopeError,
)

_GUIDANCE: dict[type[HospitableError], str] = {
    HospitableAuthError: (
        "Hospitable rejected the token. Reauthenticate the selected account."
    ),
    HospitableForbiddenError: (
        "Hospitable denied access. Check the selected account's access."
    ),
    HospitableScopeError: (
        "The selected account lacks the required API scope. Check its API access."
    ),
    HospitableNotFoundError: (
        "The message was not found in the selected account or is no longer available "
        "for editing. Check the account and look up the pending schedule again."
    ),
    HospitableRequestValidationError: (
        "Hospitable rejected the update. Check the input and the pending schedule."
    ),
    HospitableScheduleAdmissionError: (
        "No update submitted. Check the selected account and the action inputs."
    ),
    HospitableScheduleIndeterminateError: (
        "Hospitable did not confirm the update. Check the message in Hospitable "
        "before deciding whether to try again."
    ),
}


def update_error(
    error: HospitableError,
    selected: BoundScheduleUpdate,
    *,
    preflight: bool = False,
    replacement: bool = False,
) -> HomeAssistantError:
    """Return fixed guidance and reauthenticate only the current selected load."""
    if isinstance(error, HospitableAuthError) and selected.is_current():
        selected.entry.async_start_reauth(selected.hass)
    if isinstance(error, HospitableRateLimitError):
        wait = ceil(error.retry_after or 0)
        if preflight or error.status is None:
            prefix = "No update submitted. "
        elif replacement:
            prefix = "Hospitable rejected the update. "
        else:
            prefix = ""
        return HomeAssistantError(
            f"{prefix}Hospitable is throttling schedule updates; "
            f"retry in {wait} seconds."
        )
    if preflight:
        return _preflight_error(error)
    if replacement and isinstance(error, HospitableScheduleAdmissionError):
        return HomeAssistantError(
            "No update submitted. Check the selected account and the pending schedule."
        )
    guidance = _GUIDANCE.get(
        type(error), _GUIDANCE[HospitableScheduleIndeterminateError]
    )
    return HomeAssistantError(guidance)


def _preflight_error(error: HospitableError) -> HomeAssistantError:
    """Report that an unsuccessful schedule read never triggered a PATCH."""
    if type(error) in (
        HospitableAuthError,
        HospitableForbiddenError,
        HospitableScopeError,
    ):
        guidance = _GUIDANCE[type(error)]
    elif isinstance(error, HospitableNotFoundError):
        guidance = "Check the selected account and use IDs from the same lookup."
    else:
        guidance = "Could not obtain a complete schedule. Check the reservation lookup."
    return HomeAssistantError(f"No update submitted. {guidance}")
