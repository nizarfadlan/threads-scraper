from __future__ import annotations

__all__ = [
    "ThreadsScraper",
    "ScraperConfig",
    "RetryPolicy",
    "ThreadsAPIError",
    "ConfigError",
    "BootstrapError",
    "TransportError",
    "GraphQLDecodeError",
    "RateLimitError",
]


def __getattr__(name: str):
    if name == "ThreadsScraper":
        from .client import ThreadsScraper

        return ThreadsScraper
    if name == "ScraperConfig":
        from .config import ScraperConfig

        return ScraperConfig
    if name == "RetryPolicy":
        from .config import RetryPolicy

        return RetryPolicy
    if name in {
        "ThreadsAPIError",
        "ConfigError",
        "BootstrapError",
        "TransportError",
        "GraphQLDecodeError",
        "RateLimitError",
    }:
        from . import exceptions

        return getattr(exceptions, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
