from __future__ import annotations


class ThreadsAPIError(Exception):
    """Base error for threadsapi."""


class ConfigError(ThreadsAPIError):
    """Raised when scraper configuration is invalid."""


class BootstrapError(ThreadsAPIError):
    """Raised when runtime bootstrap state cannot be captured."""


class AuthenticationError(BootstrapError):
    """Raised when direct Threads web authentication fails."""


class InvalidCredentialsError(AuthenticationError):
    """Raised when username or password credentials are rejected."""


class TwoFactorRequired(AuthenticationError):
    """Raised when login requires a two-factor verification code."""

    def __init__(self, challenge: object, message: str = "two-factor authentication required"):
        super().__init__(message)
        self.challenge = challenge


class TwoFactorError(AuthenticationError):
    """Raised when two-factor verification fails."""


class PasswordEncryptionUnavailable(AuthenticationError):
    """Raised when a safe Threads web encrypted password cannot be generated."""


class TransportError(ThreadsAPIError):
    """Raised when a GraphQL request cannot be completed."""


class GraphQLDecodeError(TransportError):
    """Raised when a GraphQL response cannot be decoded."""


class RateLimitError(TransportError):
    """Raised when GraphQL retries are exhausted due to rate limiting."""
