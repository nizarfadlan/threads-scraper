from __future__ import annotations

import base64
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from .bootstrap import BootstrapResult, HtmlTokenExtractor
from .config import LoginConfig
from .exceptions import (
    AuthenticationError,
    InvalidCredentialsError,
    PasswordEncryptionUnavailable,
    TwoFactorError,
    TwoFactorRequired,
)
from .session import TokenStore

logger = logging.getLogger(__name__)

DEFAULT_THREADS_WEB_APP_ID = "238260118697367"
DEFAULT_THREADS_ASBD_ID = "359341"
PASSWORD_METADATA_USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


@dataclass(slots=True, frozen=True)
class TwoFactorChallenge:
    identifier: str
    username: str
    device_id: str
    verification_method: str = "3"
    jazoest: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


class PasswordEncryptor(Protocol):
    async def encrypt(
        self,
        password: str,
        *,
        html: str,
        js_urls: list[str],
        client: httpx.AsyncClient,
        timestamp: int | None = None,
    ) -> str: ...


class ThreadsPasswordEncryptor:
    """Generates Threads web `enc_password` values when encryption metadata is available."""

    def __init__(self, base_url: str = "https://www.threads.com"):
        self._metadata_url = f"{base_url.rstrip('/')}/login"

    async def encrypt(
        self,
        password: str,
        *,
        html: str,
        js_urls: list[str],
        client: httpx.AsyncClient,
        timestamp: int | None = None,
    ) -> str:
        context = await self._load_context(html=html, js_urls=js_urls, client=client)
        if context is None:
            raise PasswordEncryptionUnavailable("Threads web password encryption metadata was not found")
        return self._encrypt_with_context(password, context=context, timestamp=timestamp)

    async def _load_context(
        self,
        *,
        html: str,
        js_urls: list[str],
        client: httpx.AsyncClient,
    ) -> tuple[int, str] | None:
        context = self._parse_context(html)
        if context:
            return context

        for url in js_urls[:12]:
            try:
                response = await client.get(url)
            except httpx.HTTPError:
                continue
            if response.status_code != 200:
                continue
            context = self._parse_context(response.text)
            if context:
                return context

        try:
            response = await client.get(
                self._metadata_url,
                headers={"User-Agent": PASSWORD_METADATA_USER_AGENT},
            )
            response.raise_for_status()
            context = self._parse_context(response.text)
            if context:
                return context
        except httpx.HTTPError:
            pass

        return None

    @staticmethod
    def _parse_context(source: str) -> tuple[int, str] | None:
        patterns = [
            r'"public_key"\s*:\s*"([0-9a-fA-F]+)"[^{}]{0,300}"key_id"\s*:\s*"?(\d+)"?',
            r'"key_id"\s*:\s*"?(\d+)"?[^{}]{0,300}"public_key"\s*:\s*"([0-9a-fA-F]+)"',
            r'public_key["\']?\s*[:=]\s*["\']([0-9a-fA-F]{64})["\'][^\n]{0,300}key_id["\']?\s*[:=]\s*["\']?(\d+)["\']?',
            r'key_id["\']?\s*[:=]\s*["\']?(\d+)["\']?[^\n]{0,300}public_key["\']?\s*[:=]\s*["\']([0-9a-fA-F]{64})["\']',
        ]
        for index, pattern in enumerate(patterns):
            match = re.search(pattern, source)
            if not match:
                continue
            if index in {0, 2}:
                public_key, key_id = match.group(1), match.group(2)
            else:
                key_id, public_key = match.group(1), match.group(2)
            return int(key_id), public_key
        return None

    @staticmethod
    def _encrypt_with_context(
        password: str,
        *,
        context: tuple[int, str],
        timestamp: int | None = None,
    ) -> str:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from nacl.public import PublicKey, SealedBox
        except ImportError as error:
            raise PasswordEncryptionUnavailable(
                "direct login password encryption requires cryptography and PyNaCl"
            ) from error

        import os

        key_id, public_key_hex = context
        resolved_timestamp = int(timestamp or time.time())
        timestamp_bytes = str(resolved_timestamp).encode("utf-8")
        password_bytes = password.encode("utf-8")
        aes_key = os.urandom(32)
        iv = b"\x00" * 12
        encrypted = AESGCM(aes_key).encrypt(iv, password_bytes, timestamp_bytes)
        ciphertext = encrypted[:-16]
        tag = encrypted[-16:]
        sealed_key = SealedBox(PublicKey(bytes.fromhex(public_key_hex))).encrypt(aes_key)
        if len(sealed_key) > 65535:
            raise PasswordEncryptionUnavailable("encrypted password key payload is too large")

        payload = bytearray()
        payload.append(1)
        payload.append(key_id)
        payload.extend(len(sealed_key).to_bytes(2, "little"))
        payload.extend(sealed_key)
        payload.extend(tag)
        payload.extend(ciphertext)
        encoded = base64.b64encode(bytes(payload)).decode("ascii")
        return f"#PWD_BROWSER:10:{resolved_timestamp}:{encoded}"


class DirectWebLoginBootstrap:
    LOGIN_PATH = "/api/v1/web/accounts/login/ajax/"
    TWO_FACTOR_PATH = "/api/v1/web/accounts/login/ajax/two_factor/"

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        app_id: str | None = None,
        asbd_id: str | None = None,
        encryptor: PasswordEncryptor | None = None,
    ):
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._app_id = app_id
        self._asbd_id = asbd_id
        self._encryptor = encryptor or ThreadsPasswordEncryptor(base_url=self._base_url)

    async def login(self, extractor: HtmlTokenExtractor, login: LoginConfig) -> BootstrapResult:
        if not login.username or not login.password:
            raise AuthenticationError("direct web login requires username and password")

        page = await self._fetch_login_page(extractor)
        enc_password = await self._encryptor.encrypt(
            login.password,
            html=page["html"],
            js_urls=page["js_urls"],
            client=self._client,
        )
        response = await self._post_login(
            username=login.username,
            enc_password=enc_password,
            jazoest=page["jazoest"],
            csrf_token=page["csrf_token"],
        )
        data = self._decode_auth_response(response)

        if self._is_two_factor_required(data):
            challenge = self._build_challenge(data, fallback_username=login.username, login=login)
            if login.two_factor_code:
                return await self.complete_two_factor(extractor, challenge, login.two_factor_code, login)
            raise TwoFactorRequired(challenge)

        self._raise_for_login_failure(data, response.status_code)
        return await self._authenticated_bootstrap(extractor, data)

    async def complete_two_factor(
        self,
        extractor: HtmlTokenExtractor,
        challenge: TwoFactorChallenge,
        code: str,
        login: LoginConfig | None = None,
    ) -> BootstrapResult:
        if not code.strip():
            raise TwoFactorError("two-factor verification code is required")

        payload = {
            "identifier": challenge.identifier,
            "username": challenge.username,
            "verificationCode": code.strip(),
            "verification_method": challenge.verification_method or "3",
            "deviceId": challenge.device_id,
            "trust_signal": str((login.trust_signal if login else False)).lower(),
            "queryParams": "{}",
            "jazoest": challenge.jazoest,
        }
        response = await self._client.post(
            f"{self._base_url}{self.TWO_FACTOR_PATH}",
            content=urlencode(payload),
            headers=self._auth_headers(self._csrf_token()),
        )
        data = self._decode_auth_response(response)
        if self._is_two_factor_required(data) or data.get("status") == "fail":
            message = data.get("message") if isinstance(data.get("message"), str) else "two-factor failed"
            raise TwoFactorError(message or "two-factor failed")
        self._raise_for_login_failure(data, response.status_code)
        return await self._authenticated_bootstrap(extractor, data)

    async def _fetch_login_page(self, extractor: HtmlTokenExtractor) -> dict[str, Any]:
        response = await self._client.get(f"{self._base_url}/login")
        response.raise_for_status()
        tokens = extractor._extract_tokens(response.text, self._cookie_map(response.cookies))
        js_urls = extractor._extract_js_urls(response.text)
        csrf_token = tokens.csrf_token or self._csrf_token()
        return {
            "html": response.text,
            "js_urls": js_urls,
            "csrf_token": csrf_token,
            "jazoest": tokens._calc_jazoest() if tokens.lsd else self._calc_jazoest(csrf_token),
        }

    async def _post_login(
        self,
        *,
        username: str,
        enc_password: str,
        jazoest: str,
        csrf_token: str,
    ) -> httpx.Response:
        payload = {
            "can_threads_signup_with_ig": "false",
            "enc_password": enc_password,
            "optIntoOneTap": "false",
            "queryParams": "{}",
            "stopDeletionNonce": "",
            "textAppStopDeletionToken": "",
            "username": username,
            "jazoest": jazoest,
        }
        return await self._client.post(
            f"{self._base_url}{self.LOGIN_PATH}",
            content=urlencode(payload),
            headers=self._auth_headers(csrf_token),
        )

    async def _authenticated_bootstrap(
        self,
        extractor: HtmlTokenExtractor,
        login_response: dict[str, Any],
    ) -> BootstrapResult:
        response = await self._client.get(self._base_url)
        response.raise_for_status()
        tokens = extractor._extract_tokens(response.text, self._cookie_map(self._client.cookies))
        tokens.mode = "authenticated"
        tokens.cookies = self._cookie_map(self._client.cookies) or tokens.cookies
        tokens.csrf_token = tokens.csrf_token or self._csrf_token()
        if not tokens.av or tokens.av == "0":
            tokens.av = self._viewer_id(login_response, tokens)
        if not tokens.fb_dtsg:
            tokens.fb_dtsg = tokens.csrf_token
        if not tokens.fetched_at:
            tokens.fetched_at = time.time()
        js_urls = extractor._extract_js_urls(response.text)
        return BootstrapResult(tokens=tokens, js_urls=js_urls, source="direct_login")

    def _auth_headers(self, csrf_token: str | None = None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Origin": self._base_url,
            "Referer": f"{self._base_url}/login",
            "X-IG-App-ID": self._app_id or DEFAULT_THREADS_WEB_APP_ID,
            "X-ASBD-ID": self._asbd_id or DEFAULT_THREADS_ASBD_ID,
            "X-Instagram-AJAX": "0",
        }
        token = csrf_token or self._csrf_token()
        if token:
            headers["X-CSRFToken"] = token
        return headers

    def _csrf_token(self) -> str:
        return str(self._client.cookies.get("csrftoken") or "")

    @staticmethod
    def _decode_auth_response(response: httpx.Response) -> dict[str, Any]:
        text = response.text.lstrip()
        for prefix in ("for (;;);", "while (1);"):
            if text.startswith(prefix):
                text = text[len(prefix):].lstrip()
                break
        if not text:
            raise AuthenticationError("empty login response")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise AuthenticationError("login response was not valid JSON") from error
        if not isinstance(data, dict):
            raise AuthenticationError("unexpected login response shape")
        return data

    @staticmethod
    def _is_two_factor_required(data: dict[str, Any]) -> bool:
        return bool(data.get("two_factor_required") or data.get("error_type") == "two_factor_required")

    @staticmethod
    def _build_challenge(
        data: dict[str, Any],
        *,
        fallback_username: str,
        login: LoginConfig,
    ) -> TwoFactorChallenge:
        info = data.get("two_factor_info") if isinstance(data.get("two_factor_info"), dict) else {}
        identifier = info.get("two_factor_identifier") or data.get("two_factor_identifier")
        device_id = info.get("device_id") or data.get("device_id")
        username = info.get("username") or data.get("username") or fallback_username
        if not isinstance(identifier, str) or not identifier:
            raise AuthenticationError("two-factor response did not include an identifier")
        if not isinstance(device_id, str) or not device_id:
            raise AuthenticationError("two-factor response did not include a device id")
        return TwoFactorChallenge(
            identifier=identifier,
            username=str(username),
            device_id=device_id,
            verification_method=login.verification_method,
            jazoest=str(data.get("jazoest") or ""),
            raw={key: value for key, value in data.items() if key not in {"verificationCode"}},
        )

    @staticmethod
    def _raise_for_login_failure(data: dict[str, Any], status_code: int) -> None:
        if data.get("authenticated") is True or data.get("status") == "ok":
            return
        error_type = data.get("error_type")
        if error_type in {"bad_password", "invalid_user", "invalid_credentials"}:
            raise InvalidCredentialsError(str(error_type))
        if data.get("status") == "fail" or status_code >= 400:
            message = data.get("message") if isinstance(data.get("message"), str) else None
            raise AuthenticationError(message or f"login failed with HTTP {status_code}")

    @staticmethod
    def _viewer_id(data: dict[str, Any], tokens: TokenStore) -> str:
        for key in ("userId", "user_id", "pk"):
            value = data.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
        user = data.get("user")
        if isinstance(user, dict):
            for key in ("id", "pk"):
                value = user.get(key)
                if isinstance(value, (str, int)) and str(value):
                    return str(value)
        return tokens.cookies.get("ds_user_id") or tokens.av or "0"

    @staticmethod
    def _cookie_map(cookies: Any) -> dict[str, str]:
        if isinstance(cookies, httpx.Cookies):
            return {cookie.name: cookie.value for cookie in cookies.jar}
        if isinstance(cookies, dict):
            return {str(key): str(value) for key, value in cookies.items() if isinstance(value, str)}
        try:
            return {cookie.name: cookie.value for cookie in cookies}
        except TypeError:
            return {}

    @staticmethod
    def _calc_jazoest(seed: str) -> str:
        return f"2{sum(ord(char) for char in seed)}" if seed else ""
