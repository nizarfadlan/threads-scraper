from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .exceptions import ConfigError

DEFAULT_GRAPHQL_URL = "https://www.threads.com/graphql/query"
DEFAULT_BASE_URL = "https://www.threads.com"
DEFAULT_APP_ID = "238260118697367"
DEFAULT_ASBD_ID = "359341"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


@dataclass(slots=True, frozen=True)
class RetryPolicy:
    """Retry and backoff policy for GraphQL requests."""

    max_retries: int = 2
    base_backoff_seconds: float = 1.0
    max_backoff_seconds: float = 8.0
    jitter_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ConfigError("retry.max_retries must be >= 0")
        if self.base_backoff_seconds <= 0:
            raise ConfigError("retry.base_backoff_seconds must be > 0")
        if self.max_backoff_seconds <= 0:
            raise ConfigError("retry.max_backoff_seconds must be > 0")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ConfigError("retry.max_backoff_seconds must be >= retry.base_backoff_seconds")
        if self.jitter_seconds < 0:
            raise ConfigError("retry.jitter_seconds must be >= 0")

    def delay_for_attempt(self, attempt: int) -> float:
        return min(self.base_backoff_seconds * (2 ** attempt), self.max_backoff_seconds)


@dataclass(slots=True, frozen=True)
class ScraperConfig:
    concurrent: int = 3
    mode: str = "anonymous"
    bootstrap_strategy: str = "auto"
    session_path: str | None = None
    persist_session: bool = False
    base_url: str = DEFAULT_BASE_URL
    graphql_url: str = DEFAULT_GRAPHQL_URL
    app_id: str | None = None
    asbd_id: str | None = None
    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: float = 30.0
    retry: RetryPolicy = RetryPolicy()

    def __post_init__(self) -> None:
        mode = self.mode.strip().lower()
        strategy = self.bootstrap_strategy.strip().lower()
        app_id = _normalize_optional_text(self.app_id)
        asbd_id = _normalize_optional_text(self.asbd_id)

        if mode not in {"anonymous", "authenticated"}:
            raise ConfigError('mode must be one of: "anonymous", "authenticated"')
        if strategy not in {"auto", "http", "browser"}:
            raise ConfigError('bootstrap_strategy must be one of: "auto", "http", "browser"')
        if self.concurrent <= 0:
            raise ConfigError("concurrent must be > 0")
        if self.timeout_seconds <= 0:
            raise ConfigError("timeout_seconds must be > 0")
        if not self.user_agent.strip():
            raise ConfigError("user_agent must not be empty")

        _validate_url("base_url", self.base_url)
        _validate_url("graphql_url", self.graphql_url)

        if self.persist_session and not self.session_path:
            raise ConfigError("session_path is required when persist_session=True")

        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "bootstrap_strategy", strategy)
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))
        object.__setattr__(self, "app_id", app_id)
        object.__setattr__(self, "asbd_id", asbd_id)

    @classmethod
    def from_env(cls, prefix: str = "THREADSAPI_") -> ScraperConfig:
        def env(name: str) -> str | None:
            value = os.getenv(f"{prefix}{name}")
            return value.strip() if isinstance(value, str) else None

        payload: dict[str, Any] = {}

        try:
            if (value := env("CONCURRENT")):
                payload["concurrent"] = int(value)
            if (value := env("MODE")):
                payload["mode"] = value
            if (value := env("BOOTSTRAP_STRATEGY")):
                payload["bootstrap_strategy"] = value
            if (value := env("SESSION_PATH")):
                payload["session_path"] = value
            if (value := env("PERSIST_SESSION")):
                payload["persist_session"] = _parse_bool(value)
            if (value := env("BASE_URL")):
                payload["base_url"] = value
            if (value := env("GRAPHQL_URL")):
                payload["graphql_url"] = value
            if (value := env("APP_ID")):
                payload["app_id"] = value
            if (value := env("ASBD_ID")):
                payload["asbd_id"] = value
            if (value := env("USER_AGENT")):
                payload["user_agent"] = value
            if (value := env("TIMEOUT_SECONDS")):
                payload["timeout_seconds"] = float(value)

            retry_payload: dict[str, Any] = {}
            if (value := env("RETRY_MAX_RETRIES")):
                retry_payload["max_retries"] = int(value)
            if (value := env("RETRY_BASE_BACKOFF_SECONDS")):
                retry_payload["base_backoff_seconds"] = float(value)
            if (value := env("RETRY_MAX_BACKOFF_SECONDS")):
                retry_payload["max_backoff_seconds"] = float(value)
            if (value := env("RETRY_JITTER_SECONDS")):
                retry_payload["jitter_seconds"] = float(value)
        except ValueError as error:
            raise ConfigError(f"invalid environment value: {error}") from error

        if retry_payload:
            payload["retry"] = RetryPolicy(**retry_payload)

        return cls(**payload)

    @classmethod
    def _normalize_payload(cls, payload: Any) -> dict[str, Any]:
        if payload is None:
            return {}
        if not isinstance(payload, dict):
            raise ConfigError("config root must be a mapping")

        allowed_keys = {field_info.name for field_info in fields(cls)}
        unknown_keys = sorted(key for key in payload.keys() if key not in allowed_keys)
        if unknown_keys:
            joined = ", ".join(unknown_keys)
            raise ConfigError(f"unknown config keys: {joined}")

        retry_raw = payload.get("retry")
        if isinstance(retry_raw, dict):
            normalized = dict(payload)
            normalized["retry"] = RetryPolicy(**retry_raw)
            return normalized
        if retry_raw is not None:
            raise ConfigError("retry must be a mapping when provided")
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ScraperConfig:
        return cls(**cls._normalize_payload(payload))

    @classmethod
    def from_yaml(cls, path: str | Path) -> ScraperConfig:
        try:
            import yaml
        except ImportError as error:
            raise RuntimeError("PyYAML is required for ScraperConfig.from_yaml") from error

        payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(payload)


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _validate_url(name: str, value: str) -> None:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigError(f"{name} must be a valid absolute http(s) URL")


def _parse_bool(raw: str) -> bool:
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"invalid boolean value: {raw!r}")
