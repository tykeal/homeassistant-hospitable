# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Verify literal substitutions operate only on the original body."""

import pytest


@pytest.mark.xfail(
    raises=ModuleNotFoundError,
    reason="T015 / spec 007 FR-008: literal nonrecursive edit is not implemented",
    strict=True,
)
@pytest.mark.parametrize(
    ("body", "pairs", "expected"),
    [
        (
            "\n  café [CODE][TIME] [CODE] [code]\t",
            (("[CODE]", "[TIME]"), ("[TIME]", "0007")),
            "\n  café [TIME]0007 [TIME] [code]\t",
        ),
        (r".* \1 .* code", ((".*", r"\2"), (r"\1", "$1")), r"\2 $1 \2 code"),
        (" a[DELETE]b ", (("[DELETE]", ""),), " ab "),
    ],
)
def test_literal_edit_preserves_unmatched_text(
    body: str, pairs: tuple[tuple[str, str], ...], expected: str
) -> None:
    """Replace every original occurrence, preserving case and literal values."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (  # type: ignore[import-not-found, import-untyped, unused-ignore]
        apply_literal_replacements,
    )

    assert apply_literal_replacements(body, pairs) == expected


@pytest.mark.xfail(
    raises=ModuleNotFoundError,
    reason="T015 / spec 007 FR-008: unsafe original span validation is missing",
    strict=True,
)
@pytest.mark.parametrize(
    ("body", "pairs"),
    [
        ("abc", (("ab", "synthetic-value"), ("bc", "right"))),
        ("abc", (("bc", "right"), ("ab", "synthetic-value"))),
        ("aaa", (("aa", "synthetic-value"),)),
        (" \t[DELETE]\n", (("[DELETE]", ""),)),
        ("[CODE]", (("[CODE]", "synthetic-value"), ("[ABSENT]", "right"))),
    ],
)
def test_literal_edit_rejects_unsafe_result(
    body: str, pairs: tuple[tuple[str, str], ...]
) -> None:
    """Reject intersecting original spans, blank output, and missing markers."""
    from custom_components.hospitable.actions.scheduled_message_placeholders import (
        apply_literal_replacements,
    )

    with pytest.raises(ValueError) as exc:
        apply_literal_replacements(body, pairs)
    assert "synthetic-value" not in str(exc.value)
    assert exc.value.__cause__ is None
    assert exc.value.__context__ is None
