from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar


@dataclass
class TokenStore:
    """Runtime state required to replay Threads requests."""

    fb_dtsg: str = ""
    lsd: str = ""
    av: str = "0"
    rev: str = ""
    hsi: str = ""
    hs: str = ""
    s: str = ""
    spin_t: str = ""
    csrf_token: str = ""
    cookies: dict[str, str] = field(default_factory=dict)
    dynamic_params: dict[str, str] = field(default_factory=dict)
    hydrated_feed: dict[str, Any] = field(default_factory=dict)
    feed_seed_params: dict[str, str] = field(default_factory=dict)
    feed_seed_headers: dict[str, str] = field(default_factory=dict)
    feed_seed_variables: dict[str, Any] = field(default_factory=dict)
    feed_pagination_params: dict[str, str] = field(default_factory=dict)
    feed_pagination_headers: dict[str, str] = field(default_factory=dict)
    feed_pagination_variables: dict[str, Any] = field(default_factory=dict)
    feed_refresh_nonce: int = 0
    fetched_at: float = 0.0
    mode: str = "anonymous"

    TTL: ClassVar[int] = 3600

    def bump_refresh_nonce(self) -> None:
        self.feed_refresh_nonce += 1

    @property
    def refresh_key(self) -> str:
        return f"{int(self.fetched_at)}-{self.feed_refresh_nonce}"

    @property
    def is_fresh(self) -> bool:
        return (time.time() - self.fetched_at) < self.TTL

    @property
    def has_replay_state(self) -> bool:
        return bool(self.lsd and (self.feed_pagination_variables or self.mode == "authenticated"))

    def as_base_params(self) -> dict[str, str]:
        params = dict(self.dynamic_params)
        viewer_id = self.av if self.mode == "authenticated" and self.av != "0" else "0"
        params.update({
            "av": self.av,
            "__user": viewer_id,
            "__a": "1",
            "__rev": self.rev,
            "__hsi": self.hsi,
            "lsd": self.lsd,
            "jazoest": self._calc_jazoest(),
            "__comet_req": "122",
            "__spin_r": self.rev,
            "__spin_b": "trunk",
            "fb_api_caller_class": "RelayModern",
            "server_timestamps": "true",
        })
        if self.fb_dtsg:
            params["fb_dtsg"] = self.fb_dtsg
        if self.hs:
            params["__hs"] = self.hs
        if self.s:
            params["__s"] = self.s
        if self.spin_t:
            params["__spin_t"] = self.spin_t
        params.setdefault("__req", "1")
        return params

    def _calc_jazoest(self) -> str:
        return f"2{sum(ord(char) for char in self.lsd)}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> TokenStore:
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        values = {key: value for key, value in payload.items() if key in allowed}
        return cls(**values)


class JsonSessionStore:
    """Loads and saves replay session state to a local secret JSON file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> TokenStore | None:
        if not self.path.exists():
            return None
        with self.path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
        if not isinstance(payload, dict):
            raise ValueError("session JSON must be an object")
        return TokenStore.from_dict(payload)

    def save(self, tokens: TokenStore) -> None:
        temp_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        with temp_path.open("w", encoding="utf-8") as file:
            json.dump(tokens.to_dict(), file, ensure_ascii=False, indent=2)
        os.chmod(temp_path, 0o600)
        temp_path.replace(self.path)
