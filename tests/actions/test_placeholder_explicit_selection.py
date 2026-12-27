# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify exact explicit selection against a complete scoped snapshot."""

from datetime import UTC, datetime

import pytest

from custom_components.hospitable.api.scheduled_messages import (
    ScheduleMode,
    exact_utc_seconds,
    parse_schedule_row,
)

_CUTOFF = exact_utc_seconds(datetime(2030, 1, 2, tzinfo=UTC))
_ID = "  synthetic/id0007  "
_MARKERS = ("[CODE]", "[TIME]")
_ROW = {
    "id": _ID,
    "scheduled_for": "2030-01-02T00:00:01Z",
    "timezone": "UTC",
    "failed": False,
    "message": "synthetic [CODE] [TIME]",
}


@pytest.mark.xfail(
    raises=ModuleNotFoundError,
    reason="T014 / spec 007 FR-006: explicit selection is not implemented",
    strict=True,
)
@pytest.mark.parametrize("neighbor_body", ["[CODE] [TIME]", None, 7])
def test_explicit_selection_ignores_unrelated_bodies(neighbor_body: object) -> None:
    """Keep the exact chosen ID and distinguish a fraction above the cutoff."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (  # type: ignore[import-not-found, import-untyped, unused-ignore]
        select_explicit_target,
    )

    chosen = parse_schedule_row(
        _ROW | {"scheduled_for": "2030-01-02T00:00:00.00000001Z"},
        mode=ScheduleMode.REPLACEMENT,
    )
    neighbor = parse_schedule_row(
        _ROW | {"id": "alternate", "message": neighbor_body},
        mode=ScheduleMode.REPLACEMENT,
    )
    assert select_explicit_target((neighbor, chosen), _ID, _MARKERS, _CUTOFF) is chosen


@pytest.mark.xfail(
    raises=ModuleNotFoundError,
    reason="T014 / spec 007 FR-006: explicit rejection is not implemented",
    strict=True,
)
@pytest.mark.parametrize(
    "changes",
    [
        {"id": _ID.strip()},
        {"sent_at": "2030-01-01T00:00:00Z"},
        {"cancelled_at": "2030-01-01T00:00:00Z"},
        {"failed": True},
        {"scheduled_for": "2030-01-02T00:00:00Z"},
        {"scheduled_for": "2030-01-01T23:59:59Z"},
        {"message": None},
        {"message": {"synthetic-private": True}},
        {"message": "synthetic [CODE]"},
        {"message": "synthetic [CODE] [TIME]\ud800"},
    ],
)
def test_explicit_invalid_target_never_falls_back(changes: dict[str, object]) -> None:
    """Reject stale or unusable evidence despite another valid marker match."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (
        select_explicit_target,
    )

    invalid = parse_schedule_row(_ROW | changes, mode=ScheduleMode.REPLACEMENT)
    alternate = parse_schedule_row(
        _ROW | {"id": "alternate"}, mode=ScheduleMode.REPLACEMENT
    )
    with pytest.raises(ValueError) as exc:
        select_explicit_target((invalid, alternate), _ID, _MARKERS, _CUTOFF)
    assert _ID not in str(exc.value)
    assert "synthetic" not in str(exc.value)
    assert all(marker not in str(exc.value) for marker in _MARKERS)
    assert exc.value.__cause__ is None
    assert exc.value.__context__ is None


@pytest.mark.xfail(
    raises=ModuleNotFoundError,
    reason="T014 / spec 007 FR-006: whole-snapshot ID uniqueness is not enforced",
    strict=True,
)
@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"sent_at": "2030-01-01T00:00:00Z", "message": None},
    ],
)
def test_explicit_id_must_be_unique_even_in_history(changes: dict[str, object]) -> None:
    """Count duplicate exact IDs even when an occurrence is already terminal."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (
        select_explicit_target,
    )

    first = parse_schedule_row(_ROW, mode=ScheduleMode.REPLACEMENT)
    duplicate = parse_schedule_row(_ROW | changes, mode=ScheduleMode.REPLACEMENT)
    with pytest.raises(ValueError):
        select_explicit_target((first, duplicate), _ID, _MARKERS, _CUTOFF)
