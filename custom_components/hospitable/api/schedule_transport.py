# SPDX-FileCopyrightText: 2026 Andrew Grimberg <tykeal@bardicgrove.org>
# SPDX-License-Identifier: Apache-2.0
"""Single-dispatch, privacy-scoped transport for scheduled-message updates."""

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import httpx2 as httpx

from custom_components.hospitable.api.auth import TokenProvider, build_auth_headers
from custom_components.hospitable.api.exceptions import HospitableScheduleAdmissionError
from custom_components.hospitable.api.scheduled_messages import (
    ScheduleCooldown,
    ScheduleExecutor,
)

# Logger-level filters are not inherited by children. Bind to emitters in
# httpx2/_client.py and httpcore2/_async, including proxy and HTTP/2 traces.
_HTTP_LOGGERS = (
    "httpx2",
    "httpcore2.connection",
    "httpcore2.http11",
    "httpcore2.http2",
    "httpcore2.proxy",
    "httpcore2.socks",
)
_PRIVATE = ContextVar("hospitable_schedule_request_is_private", default=False)


class _ScheduleLogFilter(logging.Filter):
    """Leave unrelated requests and logger levels untouched."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Suppress protocol records carrying values from the current request."""
        return not _PRIVATE.get()


@contextmanager
def _private_schedule_request() -> Iterator[None]:
    """Filter client and lower transport records while the request is in flight."""
    # Use a distinct filter per scope so one concurrent exit cannot detach
    # another request's filter. The ContextVar isolates other asyncio tasks.
    record_filter = _ScheduleLogFilter()
    loggers = tuple(logging.getLogger(name) for name in _HTTP_LOGGERS)
    for logger in loggers:
        logger.addFilter(record_filter)
    marker = _PRIVATE.set(True)
    try:
        yield
    finally:
        _PRIVATE.reset(marker)
        for logger in loggers:
            logger.removeFilter(record_filter)


class ScheduleUpdateTransport:
    """Prepare, admit, and dispatch one private update request at a time."""

    def __init__(
        self,
        token_provider: TokenProvider,
        http_client: httpx.AsyncClient,
        base_url: str,
        executor: ScheduleExecutor | None,
        cooldown: ScheduleCooldown | None,
    ) -> None:
        """Use the selected account's client, executor and transient state."""
        self._token_provider = token_provider
        self._http = http_client
        self._base_url = base_url
        self.executor: ScheduleExecutor = executor or asyncio.to_thread
        self.cooldown = ScheduleCooldown() if cooldown is None else cooldown

    async def request(
        self,
        method: str,
        path: str,
        endpoint: str,
        *,
        admit: Callable[[], None] | None,
        payload: dict[str, str] | None = None,
    ) -> httpx.Response | None:
        """Check admission across authentication and dispatch once if still valid."""
        self.cooldown.admit(endpoint)
        request = await self._prepare(method, path, endpoint, payload)
        if admit is not None:
            admit()
        self.cooldown.admit(endpoint)
        with _private_schedule_request():
            try:
                return await self._http.send(request, auth=None, follow_redirects=False)
            except httpx.RequestError, RuntimeError:
                return None

    async def _prepare(
        self, method: str, path: str, endpoint: str, payload: dict[str, str] | None
    ) -> httpx.Request:
        """Authenticate and serialize without dispatching or exposing inputs."""
        try:
            headers = await build_auth_headers(self._token_provider)
            request = self._http.build_request(
                method, f"{self._base_url}{path}", headers=headers, json=payload
            )
        except httpx.InvalidURL, ValueError, RuntimeError:
            request = None
        if request is None or self._http.is_closed:
            raise HospitableScheduleAdmissionError(
                "Could not prepare the scheduled-message request", endpoint=endpoint
            )
        return request
