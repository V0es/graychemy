"""Define the errors raised while building, running and exporting queries."""


class GraychemyError(Exception):
    """Base exception for Graychemy."""


class QueryError(GraychemyError):
    """Invalid search query."""


class CompileError(QueryError):
    """A query cannot be represented safely in Graylog syntax."""


class ModelError(GraychemyError):
    """The model cannot be used for search."""


class UnsupportedQueryError(QueryError):
    """Graylog cannot execute the requested query without losing results."""


class TransportError(GraychemyError):
    """Communication with Graylog failed."""


class GraylogTimeoutError(TransportError):
    """The HTTP operation timed out."""


class GraylogAPIError(GraychemyError):
    """Report a failed HTTP response from Graylog.

    Attributes:
        status_code: HTTP status returned by Graylog.
        endpoint: Relative API endpoint that failed.
    """

    def __init__(self, status_code: int, endpoint: str) -> None:
        """Record a failed API operation.

        Args:
            status_code: HTTP error status.
            endpoint: Relative path of the failed operation.
        """
        self.status_code = status_code
        self.endpoint = endpoint
        super().__init__(f"Graylog POST {endpoint} returned HTTP {status_code}")


class AuthenticationError(GraylogAPIError):
    """Graylog rejected the access token."""


class PermissionDeniedError(GraylogAPIError):
    """The token does not grant access to this operation."""


class SearchError(GraylogAPIError):
    """Graylog rejected the search."""


class ResponseError(GraychemyError):
    """Invalid Graylog response."""


class ResultValidationError(GraychemyError):
    """Report the position of a record that failed model validation.

    Attributes:
        position: One-based position in the result stream.
    """

    def __init__(self, position: int) -> None:
        """Record where model validation failed.

        Args:
            position: One-based position of the invalid record in the stream.
        """
        self.position = position
        super().__init__(f"Model validation failed at record {position}")


class ExportError(GraychemyError):
    """A model could not be serialized or the export file could not be written."""
