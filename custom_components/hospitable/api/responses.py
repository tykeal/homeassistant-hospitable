# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Response envelope validators for Hospitable payloads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx2 as httpx

from custom_components.hospitable.api.exceptions import (
    HospitableAuthError,
    HospitableConnectionError,
    HospitableError,
    HospitableForbiddenError,
    HospitableIncludeMissingError,
    HospitableNotFoundError,
    HospitableRateLimitError,
    HospitableRequestValidationError,
    HospitableResponseError,
    HospitableScopeError,
)
from custom_components.hospitable.api.retry import parse_retry_after


def classify_403(
    body: dict[str, Any] | None,
) -> type[HospitableScopeError] | type[HospitableForbiddenError]:
    """Classify a 403 body into scope or ordinary forbidden errors."""
    if body:
        reason = str(
            body.get("reason_phrase") or body.get("message") or body.get("error") or ""
        )
        if "scope" in reason.casefold():
            return HospitableScopeError
    return HospitableForbiddenError


def legacy_status_error(response: httpx.Response, path: str) -> HospitableError:
    """Translate status for existing callers that use provider validation details."""
    try:
        parsed = response.json()
    except ValueError:
        parsed = None
    body = parsed if isinstance(parsed, dict) else None
    trace_id = response.headers.get("x-hospitable-trace")
    status = response.status_code
    if status == 401:
        return HospitableAuthError(
            "Hospitable token was rejected",
            status=status,
            endpoint=path,
            trace_id=trace_id,
        )
    if status == 403:
        error_type = classify_403(body)
        return error_type(
            "Hospitable request is forbidden",
            status=status,
            endpoint=path,
            trace_id=trace_id,
        )
    if status == 404:
        return HospitableNotFoundError(
            "Hospitable resource was not found",
            status=status,
            endpoint=path,
            trace_id=trace_id,
        )
    if status == 400:
        # The message-send 422 uses this same Laravel envelope (FR-045).
        envelope = parse_error_envelope(body)
        return HospitableRequestValidationError(
            envelope.reason_phrase or "Hospitable rejected the request",
            field_messages=envelope.field_messages(),
            status=status,
            endpoint=path,
            trace_id=trace_id,
        )
    if status == 429:
        return HospitableRateLimitError(
            "Hospitable rate limit reached",
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
            endpoint=path,
            trace_id=trace_id,
        )
    return HospitableConnectionError(
        "Hospitable API request failed",
        status=status,
        endpoint=path,
        trace_id=trace_id,
    )


def validate_list_envelope(
    payload: dict[str, Any], *, expected_page: int
) -> list[dict[str, Any]]:
    """Validate a Laravel-style list envelope and return its items."""
    data = payload.get("data")
    meta = payload.get("meta")
    if not isinstance(data, list) or not isinstance(meta, dict):
        raise HospitableResponseError("Response envelope is malformed")
    if meta.get("current_page") != expected_page:
        raise HospitableResponseError("Response page did not match request")
    return [item for item in data if isinstance(item, dict)]


def assert_include(items: list[dict[str, Any]], key: str, *, endpoint: str) -> None:
    """Assert each item includes the requested expansion key."""
    if any(key not in item for item in items):
        raise HospitableIncludeMissingError(f"Missing include {key}", endpoint=endpoint)


@dataclass(frozen=True, slots=True)
class ErrorEnvelope:
    """A parsed Laravel-style error body.

    The same shape is returned by a ``/tasks`` 400, a message send 422,
    and a 429, so one parser serves all three. ``errors`` is absent on
    the observed 429 body, hence the tolerant default.
    """

    status_code: int | None
    reason_phrase: str | None
    errors: dict[str, list[str]]

    def field_messages(self) -> list[str]:
        """Return every per-field message, flattened.

        Returns:
            Each validation message, in field order.
        """
        return [message for messages in self.errors.values() for message in messages]


def parse_error_envelope(payload: Any) -> ErrorEnvelope:
    """Parse a Laravel-style error envelope.

    Args:
        payload: Decoded response body, of any shape.

    Returns:
        The parsed envelope. A non-mapping body, or one with no
        ``errors`` key, yields empty errors rather than raising.
    """
    if not isinstance(payload, dict):
        return ErrorEnvelope(status_code=None, reason_phrase=None, errors={})
    raw_status = payload.get("status_code")
    raw_reason = payload.get("reason_phrase") or payload.get("message")
    raw_errors = payload.get("errors")
    errors: dict[str, list[str]] = {}
    if isinstance(raw_errors, dict):
        for field, messages in raw_errors.items():
            if isinstance(messages, list):
                errors[str(field)] = [str(message) for message in messages]
            elif messages is not None:
                errors[str(field)] = [str(messages)]
    return ErrorEnvelope(
        status_code=int(raw_status) if isinstance(raw_status, int) else None,
        reason_phrase=str(raw_reason) if raw_reason is not None else None,
        errors=errors,
    )


def resolve_last_page(payload: Any, current_page: int) -> int:
    """Return a response's last page number, tolerating a bad value.

    ``int(meta["last_page"])`` raises on a null or non-numeric value,
    which would abort a whole poll over a cosmetic metadata defect. A
    value that cannot be read is treated as "this is the last page", so
    the pages already fetched are still returned.

    Args:
        payload: The decoded response envelope.
        current_page: The page number just fetched.

    Returns:
        The last page number, never below ``current_page``.
    """
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if not isinstance(meta, dict):
        return current_page
    raw = meta.get("last_page")
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        return current_page
    try:
        return max(current_page, int(raw))
    except ValueError:
        # ``raw`` is narrowed to int or str above, so a non-numeric
        # string is the only remaining way this can fail.
        return current_page
