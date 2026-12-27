# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Check marker-only targeting against complete original message bodies."""

from datetime import UTC, datetime

import pytest

from custom_components.hospitable.api.scheduled_messages import (
    ScheduleMode,
    exact_utc_seconds,
    parse_schedule_row,
)

_CUTOFF = exact_utc_seconds(datetime(2030, 1, 2, tzinfo=UTC))
_MARKERS = ("<ONE>", "<TWO>")
_CHOSEN = "mock-private-marker-match"
_ROW = {
    "id": _CHOSEN,
    "scheduled_for": "2030-01-02T00:00:02Z",
    "timezone": "UTC",
    "failed": False,
    "message": "mock-private-original <ONE> <TWO>",
}
_EARLIER = {"id": "other-id", "scheduled_for": "2030-01-02T00:00:01Z"}
_SUBSET = _EARLIER | {"message": "<ONE> <two>"}
_TERMINAL = _EARLIER | {"failed": True, "message": None}


@pytest.mark.xfail(
    raises=ImportError,
    reason="T020 / spec 007 FR-006, FR-007: provably unique marker selection absent",
    strict=True,
)
@pytest.mark.parametrize(
    ("changes", "guide"),
    [
        ([], "No pending message.*markers"),
        ([_SUBSET], "No pending message.*markers"),
        ([_SUBSET, {}], None),
        ([{}, _SUBSET], None),
        ([_TERMINAL, {}], None),
        ([{}, _EARLIER], "multiple pending messages.*lookup ID"),
        ([_EARLIER, {}], "multiple pending messages.*lookup ID"),
        ([{}, _EARLIER | {"message": None}], "read.*text"),
        ([_EARLIER | {"message": {"mock-private-original": 1}}, {}], "read.*text"),
        ([{}, _EARLIER | {"message": "\ud800"}], "read.*text"),
        ([{}, {"failed": True, "message": None}], "ID.*not unique"),
        (
            [{}, {"scheduled_for": "2030-01-02T00:00:00Z", "message": None}],
            "ID.*not unique",
        ),
        (
            [{}, _EARLIER | {"scheduled_for": "2030-01-02T00:00:00Z", "message": []}],
            None,
        ),
    ],
)
def test_marker_selection_requires_proof_across_the_snapshot(
    changes: list[dict[str, object]], guide: str | None
) -> None:
    """Require one all-marker match, ignoring only terminal or due bodies."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (  # type: ignore[attr-defined]
        select_marker_target,
    )

    rows = tuple(
        parse_schedule_row(_ROW | change, mode=ScheduleMode.REPLACEMENT)
        for change in changes
    )
    if guide is None:
        selected = select_marker_target(rows, _MARKERS, _CUTOFF)
        assert selected is next(row for row in rows if row.id == _CHOSEN)
    else:
        with pytest.raises(ValueError, match=guide) as exc:
            select_marker_target(rows, _MARKERS, _CUTOFF)
        assert exc.value.__cause__ is exc.value.__context__ is None
        for private in (_CHOSEN, "mock-private-original", *_MARKERS):
            assert private not in str(exc.value)
