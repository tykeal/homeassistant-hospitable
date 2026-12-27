# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Test the exact scheduled-message PATCH wire contract."""

import json
from datetime import UTC, datetime

import httpx2 as httpx
import pytest

from custom_components.hospitable.api.auth import StaticTokenProvider
from custom_components.hospitable.api.const import BASE_URL
from custom_components.hospitable.api.exceptions import HospitableScheduleAdmissionError
from custom_components.hospitable.api.write_client import HospitableWriteClient

PATCH_PATH = "/scheduled-messages/{id}"
TEXT = "  Mock revised message\nwith {{placeholder}} and café  "
MINUTE = "2099-07-01 15:30"
INSTANT = datetime(2099, 7, 1, 19, 30, tzinfo=UTC)
PENDING_ID = "mock-update-id"
PENDING = {
    "id": PENDING_ID,
    "scheduled_for": "2099-07-01T15:30:00-04:00",
    "timezone": "America/New_York",
    "failed": False,
}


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
    admitted = False

    def admit() -> None:
        """Confirm the final guard runs before transport."""
        nonlocal admitted
        assert not seen
        admitted = True

    def respond(request: httpx.Request) -> httpx.Response:
        """Check the actual transport target, authentication, and payload."""
        assert admitted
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
            await client.reschedule_scheduled_message(
                identifier,
                MINUTE,
                verified_zone="America/New_York",
                requested_utc=INSTANT,
                admit=admit,
            )
        else:
            await client.edit_scheduled_message(identifier, TEXT, admit=admit)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("identifier", "message"),
    [(" ", TEXT), ("\ud800", TEXT), (PENDING_ID, " \t"), (PENDING_ID, "\ud800")],
)
async def test_invalid_patch_cannot_reach_transport(
    synthetic_token: str, identifier: str, message: str
) -> None:
    """Reject malformed inputs and non-serializable Unicode before dispatch."""

    def unexpected(_request: httpx.Request) -> httpx.Response:
        """Fail on any remote work for an inadmissible payload."""
        pytest.fail("No HTTP call allowed for invalid input")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as session:
        client = HospitableWriteClient(StaticTokenProvider(synthetic_token), session)
        with pytest.raises(HospitableScheduleAdmissionError) as error:
            await client.edit_scheduled_message(identifier, message)
    assert error.value.__context__ is error.value.__cause__ is None
    assert error.value.endpoint == PATCH_PATH
