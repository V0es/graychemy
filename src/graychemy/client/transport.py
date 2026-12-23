"""Manage authenticated HTTP connections, timeouts and response lifetimes."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx

from graychemy.exceptions import (
    AuthenticationError,
    GraylogAPIError,
    GraylogTimeoutError,
    PermissionDeniedError,
    SearchError,
    TransportError,
)


class Transport:
    """Manage authenticated HTTP requests and active response lifetimes.

    Note:
        Environment proxy settings are ignored. Requests are not retried.
    """

    def __init__(
        self, url: str, token: str, timeout: float, transport: httpx.AsyncBaseTransport | None
    ) -> None:
        """Configure the shared asynchronous HTTP client.

        Args:
            url: Base URL of the Graylog REST API, including /api.
            token: Graylog access token used as the HTTP Basic username.
            timeout: Timeout in seconds for HTTP operations.
            transport: Optional backend for handling HTTP requests.
        """
        self._client = httpx.AsyncClient(
            base_url=url,
            auth=(token, "token"),
            headers={"X-Requested-By": "graychemy"},
            timeout=timeout,
            transport=transport,
            trust_env=False,
        )
        self._active: set[httpx.Response] = set()

    async def aclose(self) -> None:
        """Close every active response and release the HTTP connection pool."""
        try:
            for response in tuple(self._active):
                await response.aclose()
        finally:
            self._active.clear()
            await self._client.aclose()

    @asynccontextmanager
    async def post(
        self, endpoint: str, body: dict[str, object], accept: str
    ) -> AsyncGenerator[httpx.Response]:
        """Open a streaming POST response and translate HTTP errors.

        Args:
            endpoint: API path relative to the configured base URL.
            body: JSON request parameters.
            accept: Requested response media type.

        Yields:
            An open response that is closed when the context exits.

        Raises:
            GraylogAPIError: Graylog returns a failing HTTP status.
            GraylogTimeoutError: An HTTP operation times out.
            TransportError: Another HTTP transport failure occurs.
        """
        try:
            async with self._client.stream(
                "POST", endpoint, json=body, headers={"Accept": accept}
            ) as response:
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    status = response.status_code
                    error = {
                        401: AuthenticationError,
                        403: PermissionDeniedError,
                        400: SearchError,
                        422: SearchError,
                    }.get(status, GraylogAPIError)
                    raise error(status, endpoint) from exc
                self._active.add(response)
                try:
                    yield response
                finally:
                    self._active.discard(response)
        except httpx.TimeoutException as exc:
            raise GraylogTimeoutError(f"Timeout during POST {endpoint}") from exc
        except httpx.RequestError as exc:
            raise TransportError(f"Request failed during POST {endpoint}") from exc
