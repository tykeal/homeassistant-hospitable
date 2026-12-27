# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Voluptuous schemas for Hospitable services (FR-010, FR-014)."""

from __future__ import annotations

import re
from typing import TypeGuard

import probatio as vol
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from custom_components.hospitable.actions.scheduled_message_time import (
    parse_local_minute,
)

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_ENTITY_ID = "entity_id"
ATTR_RESERVATION_UUID = "reservation_uuid"
ATTR_BODY = "body"
ATTR_IMAGES = "images"
ATTR_SENDER_ID = "sender_id"
ATTR_SCHEDULED_MESSAGE_ID = "scheduled_message_id"
ATTR_MESSAGE = "message"
ATTR_NEW_SEND_TIME = "new_send_time"
ATTR_INCLUDE_MESSAGE = "include_message"
ATTR_REPLACEMENTS = "replacements"

# Upstream accepts at most three images, each at most 5MB. Only the
# count is enforceable client-side; the size is not knowable from a URI.
MAX_IMAGES = 3


def non_empty_text(value: str) -> str:
    """Validate that a message body carries actual content.

    Args:
        value: Candidate message body.

    Returns:
        The value unchanged.

    Raises:
        vol.Invalid: The value is blank or whitespace only.
    """
    if not value.strip():
        raise vol.Invalid("body must not be empty")
    return value


SEND_MESSAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_RESERVATION_UUID): cv.string,
        vol.Required(ATTR_BODY): vol.All(cv.string, non_empty_text),
        vol.Optional(ATTR_IMAGES): vol.All(
            cv.ensure_list, [cv.url], vol.Length(max=MAX_IMAGES)
        ),
        vol.Optional(ATTR_SENDER_ID): cv.string,
    }
)


ATTR_PROPERTY_ID = "property_id"
ATTR_LOOKFORWARD_DAYS = "lookforward_days"
ATTR_LOOKBACKWARD_DAYS = "lookbackward_days"

# Every service accepts the optional config_entry_id (FR-029, FR-008).
# The reservation-targeted services additionally accept EITHER an
# entity_id OR a reservation_uuid; exactly one is required, which
# voluptuous cannot express here because either may be omitted. The
# exactly-one rule is enforced in `helpers.resolve_reservation_uuid` so
# that its message can name both fields (FR-044).
_RESERVATION_TARGET = {
    vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
    vol.Optional(ATTR_RESERVATION_UUID): cv.string,
}

GET_MESSAGES_SCHEMA = vol.Schema(dict(_RESERVATION_TARGET))

_UUID_TEXT = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I
)


def is_reservation_uuid(value: object) -> TypeGuard[str]:
    """Accept only explicit UUID text, without trimming or coercion."""
    return isinstance(value, str) and _UUID_TEXT.fullmatch(value) is not None


_SCHEDULE_LOOKUP_FIELDS = frozenset(
    {ATTR_CONFIG_ENTRY_ID, ATTR_ENTITY_ID, ATTR_RESERVATION_UUID, ATTR_INCLUDE_MESSAGE}
)


def _scheduled_lookup_data(data: dict[str, object]) -> dict[str, object]:
    """Check lookup inputs without sending raw validation data to HA's debug log."""
    if not data.keys() <= _SCHEDULE_LOOKUP_FIELDS:
        raise ServiceValidationError(
            "Use only supported fields: reservation_uuid, entity_id, "
            "config_entry_id and include_message."
        )
    if not isinstance(data.get(ATTR_INCLUDE_MESSAGE, False), bool):
        raise ServiceValidationError("include_message must be a boolean.")
    for field in (ATTR_CONFIG_ENTRY_ID, ATTR_ENTITY_ID):
        if field in data and not isinstance(data[field], str):
            raise ServiceValidationError(f"{field} must be text.")
    # The action-specific resolver validates the exact target and UUID.
    return data


GET_SCHEDULED_MESSAGES_SCHEMA = vol.Schema(_scheduled_lookup_data)


def _utf8_text(value: object) -> TypeGuard[str]:
    """Accept exact text, including the empty string, if it encodes as UTF-8."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _nonblank_utf8(value: object) -> bool:
    """Accept nonblank text that encodes as UTF-8 without normalization."""
    return _utf8_text(value) and bool(value.strip())


def _validate_update_fields(data: dict[str, object], required: set[str]) -> None:
    """Check exact keys and types without exposing invalid service data to HA logs."""
    allowed = required | {ATTR_CONFIG_ENTRY_ID}
    if not required <= data.keys() <= allowed or not all(
        _nonblank_utf8(value) for value in data.values()
    ):
        fields = ", ".join(sorted(required))
        # HA logs raw service data on probatio.Invalid, so use a safe HA error.
        raise ServiceValidationError(
            f"No update submitted. Provide nonblank text for {fields}. "
            "Only these fields and the optional config_entry_id are accepted."
        )


def _edit_update_data(data: dict[str, object]) -> dict[str, object]:
    """Validate edit-only values before account selection or remote work."""
    _validate_update_fields(data, {ATTR_SCHEDULED_MESSAGE_ID, ATTR_MESSAGE})
    return data


EDIT_SCHEDULED_MESSAGE_SCHEMA = vol.Schema(_edit_update_data)


def _reschedule_update_data(data: dict[str, object]) -> dict[str, object]:
    """Validate time-only inputs before account selection or remote work."""
    _validate_update_fields(
        data, {ATTR_SCHEDULED_MESSAGE_ID, ATTR_RESERVATION_UUID, ATTR_NEW_SEND_TIME}
    )
    if not is_reservation_uuid(data[ATTR_RESERVATION_UUID]):
        raise ServiceValidationError(
            "No update submitted. Provide the reservation_uuid from the same lookup."
        )
    parse_local_minute(data[ATTR_NEW_SEND_TIME])
    return data


RESCHEDULE_SCHEDULED_MESSAGE_SCHEMA = vol.Schema(_reschedule_update_data)

_REPLACEMENT_REQUIRED = frozenset({ATTR_RESERVATION_UUID, ATTR_REPLACEMENTS})
_REPLACEMENT_OPTIONAL = frozenset({ATTR_CONFIG_ENTRY_ID, ATTR_SCHEDULED_MESSAGE_ID})
_REPLACEMENT_PAIR_GUIDANCE = (
    "No update submitted. Provide one marker/value pair or a nonempty list of "
    "pairs. Use unique nonblank text markers and text values."
)


def _replacement_pairs(value: object) -> tuple[tuple[str, str], ...]:
    """Normalize native pairs without converting or trimming any text."""
    if not isinstance(value, list | tuple) or not value:
        raise ServiceValidationError(_REPLACEMENT_PAIR_GUIDANCE)
    raw_pairs = (value,) if len(value) == 2 and isinstance(value[0], str) else value
    pairs: list[tuple[str, str]] = []
    markers: set[str] = set()
    for pair in raw_pairs:
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            raise ServiceValidationError(_REPLACEMENT_PAIR_GUIDANCE)
        marker, text = pair
        if (
            not _utf8_text(marker)
            or not marker.strip()
            or not _utf8_text(text)
            or marker in markers
        ):
            raise ServiceValidationError(_REPLACEMENT_PAIR_GUIDANCE)
        markers.add(marker)
        pairs.append((marker, text))
    return tuple(pairs)


def _replacement_data(data: dict[str, object]) -> dict[str, object]:
    """Check the complete replacement input before account selection or remote work."""
    if not (
        _REPLACEMENT_REQUIRED
        <= data.keys()
        <= _REPLACEMENT_REQUIRED | _REPLACEMENT_OPTIONAL
    ):
        raise ServiceValidationError(
            "No update submitted. Provide reservation_uuid and replacements. "
            "Only scheduled_message_id and config_entry_id are also accepted."
        )
    if not is_reservation_uuid(data[ATTR_RESERVATION_UUID]):
        raise ServiceValidationError(
            "No update submitted. Use the reservation_uuid from the lookup."
        )
    for field in _REPLACEMENT_OPTIONAL:
        if field in data and not _nonblank_utf8(data[field]):
            raise ServiceValidationError(
                f"No update submitted. Use nonblank text for {field}."
            )
    return data | {ATTR_REPLACEMENTS: _replacement_pairs(data[ATTR_REPLACEMENTS])}


REPLACE_SCHEDULED_MESSAGE_PLACEHOLDERS_SCHEMA = vol.Schema(_replacement_data)

# contracts/services.md marks find_reservation's reservation_uuid as
# required. FR-044 is broader and governs: a service that targets a
# reservation MUST accept an entity_id too. The schema therefore
# accepts both and defers the exactly-one rule to the shared resolver,
# which is a superset of the contract rather than a departure from it.
FIND_RESERVATION_SCHEMA = vol.Schema(dict(_RESERVATION_TARGET))

GET_RESERVATIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_PROPERTY_ID): cv.string,
        vol.Optional("entity_id"): vol.Any(cv.entity_ids, cv.entity_id),
        vol.Optional("device_id"): vol.Any("none", vol.All(cv.ensure_list, [str])),
        vol.Optional(ATTR_LOOKFORWARD_DAYS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=1095)
        ),
        vol.Optional(ATTR_LOOKBACKWARD_DAYS): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=365)
        ),
    }
)

GET_PROPERTY_INFO_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_PROPERTY_ID): cv.string,
        vol.Optional("entity_id"): vol.Any(cv.entity_ids, cv.entity_id),
        vol.Optional("device_id"): vol.Any("none", vol.All(cv.ensure_list, [str])),
    }
)

LIST_PROPERTIES_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)
