# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Fill literal markers in a pending scheduled message without returning data."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from fractions import Fraction

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError

from custom_components.hospitable.actions import scheduled_message_placeholders
from custom_components.hospitable.actions.helpers import bind_schedule_update
from custom_components.hospitable.actions.scheduled_message_update_errors import (
    update_error,
)
from custom_components.hospitable.actions.schemas import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_REPLACEMENTS,
    ATTR_RESERVATION_UUID,
    ATTR_SCHEDULED_MESSAGE_ID,
)
from custom_components.hospitable.api.exceptions import HospitableError
from custom_components.hospitable.api.scheduled_messages import (
    ScheduledMessage,
    exact_utc_seconds,
)


@dataclass(frozen=True, slots=True)
class _PreparedEdit:
    """Hold only the private text, ID and exact instant needed for admission."""

    identifier: str = field(repr=False)
    text: str = field(repr=False)
    original_instant: Fraction


def _prepare_edit(
    rows: tuple[ScheduledMessage, ...],
    identifier: str | None,
    pairs: tuple[tuple[str, str], ...],
) -> _PreparedEdit:
    """Select and edit the snapshot off the event loop using a fresh cutoff."""
    markers = tuple(marker for marker, _ in pairs)
    cutoff = exact_utc_seconds(datetime.now(UTC))
    chosen = (
        scheduled_message_placeholders.select_marker_target(rows, markers, cutoff)
        if identifier is None
        else scheduled_message_placeholders.select_explicit_target(
            rows, identifier, markers, cutoff
        )
    )
    # Selection has established both facts; no partial evidence can reach PATCH.
    assert chosen.message is not None
    assert chosen.exact_scheduled_for is not None
    return _PreparedEdit(
        chosen.id,
        scheduled_message_placeholders.apply_literal_replacements(
            chosen.message, pairs
        ),
        chosen.exact_scheduled_for,
    )


async def async_handle_replace_scheduled_message_placeholders(
    hass: HomeAssistant, call: ServiceCall
) -> None:
    """Read once under the pinned account and attempt at most one text update."""
    identifier = call.data.get(ATTR_SCHEDULED_MESSAGE_ID)
    selected = bind_schedule_update(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    try:
        rows = await selected.client.get_schedule_for_update(
            call.data[ATTR_RESERVATION_UUID], include_message=True, admit=selected.admit
        )
    except HospitableError as error:
        failure = update_error(error, selected, preflight=True, replacement=True)
    else:
        try:
            prepared = await hass.async_add_executor_job(
                _prepare_edit, rows, identifier, call.data[ATTR_REPLACEMENTS]
            )
        except scheduled_message_placeholders.PlaceholderPreparationError as error:
            failure = ServiceValidationError(f"No update submitted. {error}")
        else:
            try:
                await selected.client.replace_scheduled_message_text(
                    prepared.identifier,
                    prepared.text,
                    original_instant=prepared.original_instant,
                    admit=selected.admit,
                )
            except HospitableError as error:
                failure = update_error(error, selected, replacement=True)
            else:
                return
    # Provider or executor exceptions must not enter the HA error chain.
    raise failure
