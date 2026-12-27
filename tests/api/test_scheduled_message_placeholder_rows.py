# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify typed schedule rows keep body, ID and time evidence distinct."""

from fractions import Fraction

import pytest

from custom_components.hospitable.api.scheduled_messages import parse_schedule_row

ROW = {
    "id": "  opaque/é?#0007  ",
    "scheduled_for": "2030-01-01T06:30:00Z",
    "timezone": "UTC",
    "failed": False,
}


@pytest.mark.xfail(
    raises=ImportError,
    reason="T004 / spec 007 FR-002, FR-006: typed body-aware mode is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("fields", "expected", "malformed"),
    [
        ({}, None, False),
        ({"message": None}, None, False),
        ({"message": ""}, "", False),
        ({"message": " \n\t"}, " \n\t", False),
        ({"message": "  synthetic-é text\n"}, "  synthetic-é text\n", False),
        ({"message": {"synthetic-private": 7}}, None, True),
        ({"message": 7}, None, True),
    ],
)
def test_row_distinguishes_body_evidence(
    fields: dict[str, object], expected: str | None, malformed: bool
) -> None:
    """Keep default metadata unchanged and never retain a raw invalid value."""
    assert parse_schedule_row(ROW | fields) == parse_schedule_row(ROW)

    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleMode,
    )

    result = parse_schedule_row(ROW | fields, mode=ScheduleMode.WITH_BODY)  # type: ignore[call-arg]
    assert result.message == expected  # type: ignore[attr-defined]
    assert result.message_malformed is malformed  # type: ignore[attr-defined]
    assert "synthetic" not in repr(result)


@pytest.mark.xfail(
    raises=ImportError,
    reason="T004 / spec 007 FR-006, FR-009: replacement time evidence is missing",
    strict=True,
)
def test_replacement_row_retains_submicrosecond_instant() -> None:
    """Keep an exact positive fraction distinct from the legacy datetime."""
    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleMode,
    )

    exact_row = ROW | {"scheduled_for": "2030-01-01T11:00:00.00000001+04:30"}
    offset = parse_schedule_row(exact_row, mode=ScheduleMode.REPLACEMENT)  # type: ignore[call-arg]
    utc = parse_schedule_row(  # type: ignore[call-arg]
        ROW | {"scheduled_for": "2030-01-01T06:30:00.000000010Z"},
        mode=ScheduleMode.REPLACEMENT,
    )
    whole = parse_schedule_row(ROW, mode=ScheduleMode.REPLACEMENT)  # type: ignore[call-arg]
    assert offset.id == ROW["id"]
    assert offset.timezone == "UTC"
    assert offset.scheduled_for == whole.scheduled_for
    assert offset.exact_scheduled_for == utc.exact_scheduled_for  # type: ignore[attr-defined]
    assert (
        offset.exact_scheduled_for - whole.exact_scheduled_for  # type: ignore[attr-defined]
        == Fraction(1, 100_000_000)
    )


@pytest.mark.xfail(
    raises=ImportError,
    reason="T004 / spec 007 FR-006: replacement ID validation is missing",
    strict=True,
)
@pytest.mark.parametrize("identifier", [" \t", "\ud800"])
def test_replacement_row_requires_nonblank_utf8_id(identifier: str) -> None:
    """Reject unusable opaque IDs only when gathering replacement evidence."""
    assert parse_schedule_row(ROW | {"id": identifier}).id == identifier

    from custom_components.hospitable.api.scheduled_messages import (  # type: ignore[attr-defined]
        ScheduleMode,
    )

    with pytest.raises(ValueError):
        parse_schedule_row(ROW | {"id": identifier}, mode=ScheduleMode.REPLACEMENT)  # type: ignore[call-arg]
