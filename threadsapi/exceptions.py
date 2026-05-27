from __future__ import annotations


class ThreadsAPIError(Exception):
    """Base error for threadsapi."""


class ConfigError(ThreadsAPIError):
    """Raised when scraper configuration is invalid."""


class BootstrapError(ThreadsAPIError):
    """Raised when runtime bootstrap state cannot be captured."""


class TransportError(ThreadsAPIError):
    """Raised when a GraphQL request cannot be completed."""


class GraphQLDecodeError(TransportError):
    """Raised when a GraphQL response cannot be decoded."""


class RateLimitError(TransportError):
    """Raised when GraphQL retries are exhausted due to rate limiting."""
