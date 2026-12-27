# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Test the exact scheduled-message PATCH wire contract."""

import json
from datetime import UTC, datetime

import httpx2 as httpx
import pytest

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.write_client import HospitableWriteClient

PATCH_PATH = "/scheduled-messages/{id}"
TEXT = "  Mock revised message\nwith {{placeholder}} and café  "
MINUTE = "2099-07-01 15:30"
INSTANT = datetime(2099, 7, 1, 19, 30, tzinfo=UTC)
PENDING = {
    "id": "mock-update-id",
    "scheduled_for": "2099-07-01T15:30:00-04:00",
    "timezone": "America/New_York",
    "failed": False,
}


@pytest.mark.xfail(
    raises=AttributeError,
    reason="TDD red phase: spec 006 FR-002: typed PATCH variants are missing",
    strict=True,
)
@pytest.mark.parametrize("reschedule", [False, True], ids=["edit", "reschedule"])
@pytest.mark.parametrize(
    ("identifier", "segment"),
    [
        ("mock/one\\two%2F?# café", "mock%2Fone%5Ctwo%252F%3F%23%20caf%C3%A9"),
        (" padded\t% ", "%20padded%09%25%20"),
        (".", "%2E"),
        ("..", "%2E%2E"),
    ],
)
async def test_exact_patch(
    synthetic_token: str, identifier: str, segment: str, reschedule: bool
) -> None:
    """Send exactly one authenticated request with one untouched field."""
    expected = {"scheduled_for": MINUTE} if reschedule else {"message": TEXT}
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Check the actual transport target, authentication, and payload."""
        seen.append(request)
        assert request.method == "PATCH"
        assert request.url.raw_path == f"/v2/scheduled-messages/{segment}".encode()
        assert request.url.host == httpx.URL(BASE_URL).host
        assert request.headers["Authorization"] == f"Bearer {synthetic_token}"
        assert json.loads(request.content) == expected
        return httpx.Response(
            200, json={"data": PENDING | {"id": identifier, "message": TEXT}}
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        if reschedule:
            result = await client.reschedule_scheduled_message(  # type: ignore[attr-defined]
                identifier,
                MINUTE,
                verified_zone="America/New_York",
                requested_utc=INSTANT,
            )
        else:
            result = await client.edit_scheduled_message(  # type: ignore[attr-defined]
                identifier, TEXT
            )
    assert result is None
    assert len(seen) == 1
