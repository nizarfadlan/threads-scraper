import json
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from threadsapi.bootstrap import BootstrapResult
from threadsapi.config import LoginConfig
from threadsapi.exceptions import (
    AuthenticationError,
    InvalidCredentialsError,
    PasswordEncryptionUnavailable,
    TwoFactorError,
    TwoFactorRequired,
)
from threadsapi.session import TokenStore
from threadsapi.web_auth import (
    DirectWebLoginBootstrap,
    PASSWORD_METADATA_USER_AGENT,
    ThreadsPasswordEncryptor,
    TwoFactorChallenge,
)


class FakeEncryptor:
    """Password encryptor that returns a fixed token without needing real crypto."""

    async def encrypt(self, password, *, html, js_urls, client, timestamp=None):
        return f"#PWD_FAKE:10:{int(timestamp or time.time())}:{password}"


class FakeLoginResponse:
    """Simulates httpx.Response for login responses."""

    status_code = 200
    text = ""

    def __init__(self, data, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(data)
        self.cookies = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            from httpx import HTTPStatusError
            raise HTTPStatusError("error", request=Mock(), response=Mock(status_code=self.status_code))


class FakeHtmlExtractor:
    """Minimal HtmlTokenExtractor that returns enough tokens for authenticated bootstrap."""

    def _extract_tokens(self, html, cookies=None, **_):
        store = TokenStore()
        store.lsd = "extracted-lsd"
        store.csrf_token = "extracted-csrf"
        store.mode = "authenticated"
        store.cookies = cookies or {}
        return store

    def _extract_js_urls(self, html):
        return ["https://cdn.example/bundle.js"]

    def _calc_jazoest(self, seed=""):
        return f"2{sum(ord(c) for c in seed)}"


class WebAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = AsyncMock()
        self.extractor = FakeHtmlExtractor()
        self.login_config = LoginConfig(
            username="alice",
            password="secret",
        )

    def _make_bootstrap(self, encryptor=None, app_id="238260118697367", asbd_id="359341"):
        return DirectWebLoginBootstrap(
            client=self.client,
            base_url="https://www.threads.com",
            app_id=app_id,
            asbd_id=asbd_id,
            encryptor=encryptor or FakeEncryptor(),
        )

    async def test_login_requires_username_and_password(self):
        bootstrap = self._make_bootstrap()

        with self.assertRaises(AuthenticationError):
            await bootstrap.login(self.extractor, LoginConfig())

        with self.assertRaises(AuthenticationError):
            await bootstrap.login(self.extractor, LoginConfig(username="alice"))

    async def test_successful_login_returns_authenticated_bootstrap(self):
        bootstrap = self._make_bootstrap()
        self.client.get = AsyncMock(return_value=FakeLoginResponse(
            {"authenticated": True, "userId": "12345", "user": {"id": "12345"}}
        ))
        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"authenticated": True, "userId": "12345"}
        ))
        self.client.cookies = Mock()
        self.client.cookies.get = Mock(return_value="")

        result = await bootstrap.login(self.extractor, self.login_config)

        self.assertIsInstance(result, BootstrapResult)
        self.assertEqual(result.source, "direct_login")
        self.assertEqual(result.tokens.mode, "authenticated")

    async def test_two_factor_required_without_code_raises(self):
        bootstrap = self._make_bootstrap()
        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))
        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"two_factor_required": True, "error_type": "two_factor_required",
             "two_factor_info": {"two_factor_identifier": "AWT123", "device_id": "dev-abc"}},
            status_code=400,
        ))

        with self.assertRaises(TwoFactorRequired) as ctx:
            await bootstrap.login(self.extractor, self.login_config)

        self.assertIsInstance(ctx.exception.challenge, TwoFactorChallenge)
        self.assertEqual(ctx.exception.challenge.identifier, "AWT123")
        self.assertEqual(ctx.exception.challenge.device_id, "dev-abc")

    async def test_two_factor_required_with_code_submits_automatically(self):
        bootstrap = self._make_bootstrap()
        login = LoginConfig(username="alice", password="secret", two_factor_code="123456")

        calls = []

        async def post_side_effect(url, **kwargs):
            calls.append(url)
            if "two_factor" in url:
                return FakeLoginResponse({"authenticated": True, "userId": "12345"})
            return FakeLoginResponse(
                {"two_factor_required": True, "error_type": "two_factor_required",
                 "two_factor_info": {"two_factor_identifier": "AWT123", "device_id": "dev-abc"}},
                status_code=400,
            )

        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))
        self.client.post = AsyncMock(side_effect=post_side_effect)
        self.client.cookies = Mock()
        self.client.cookies.get = Mock(return_value="")

        result = await bootstrap.login(self.extractor, login)

        self.assertEqual(result.source, "direct_login")
        # Both login and 2FA POSTs happened
        self.assertIn("/two_factor/", calls[1])

    async def test_complete_two_factor_submits_expected_fields(self):
        bootstrap = self._make_bootstrap()
        challenge = TwoFactorChallenge(
            identifier="AWT123",
            username="alice",
            device_id="dev-abc",
            verification_method="3",
            jazoest="21967",
        )

        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"authenticated": True, "userId": "12345"}
        ))
        self.client.get = AsyncMock(return_value=FakeLoginResponse(
            {"authenticated": True, "userId": "12345"}
        ))
        self.client.cookies = Mock()
        self.client.cookies.get = Mock(return_value="")

        result = await bootstrap.complete_two_factor(
            self.extractor, challenge, "999999", self.login_config,
        )

        self.assertEqual(result.source, "direct_login")
        _, kwargs = self.client.post.call_args
        body = kwargs["content"]
        self.assertIn("identifier=AWT123", body)
        self.assertIn("verificationCode=999999", body)
        self.assertIn("verification_method=3", body)
        self.assertIn("deviceId=dev-abc", body)

    async def test_complete_two_factor_rejects_empty_code(self):
        bootstrap = self._make_bootstrap()
        challenge = TwoFactorChallenge(
            identifier="AWT123",
            username="alice",
            device_id="dev-abc",
        )

        with self.assertRaises(TwoFactorError):
            await bootstrap.complete_two_factor(self.extractor, challenge, "  ", self.login_config)

    async def test_invalid_credentials_raises(self):
        bootstrap = self._make_bootstrap()
        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))
        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"error_type": "bad_password", "status": "fail"}, status_code=400
        ))

        with self.assertRaises(InvalidCredentialsError):
            await bootstrap.login(self.extractor, self.login_config)

    async def test_login_failure_with_message_raises(self):
        bootstrap = self._make_bootstrap()
        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))
        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"status": "fail", "message": "rate limited"}, status_code=400
        ))

        with self.assertRaises(AuthenticationError):
            await bootstrap.login(self.extractor, self.login_config)

    async def test_encryption_unavailable_before_login_post(self):
        class FailingEncryptor:
            async def encrypt(self, password, *, html, js_urls, client, timestamp=None):
                raise PasswordEncryptionUnavailable("no key material found")

        bootstrap = self._make_bootstrap(encryptor=FailingEncryptor())
        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))

        with self.assertRaises(PasswordEncryptionUnavailable):
            await bootstrap.login(self.extractor, self.login_config)

        self.client.post.assert_not_called()

    async def test_challenge_raw_excludes_verification_code(self):
        challenge = TwoFactorChallenge(
            identifier="AWT123",
            username="alice",
            device_id="dev-abc",
            raw={"two_factor_identifier": "AWT123", "verificationCode": "secret"},
        )

        self.assertNotIn("secret", str(challenge))
        self.assertEqual(challenge.raw.get("verificationCode"), "secret")

    async def test_two_factor_without_jazoest_in_response_uses_empty_string(self):
        bootstrap = self._make_bootstrap()
        self.client.get = AsyncMock(return_value=FakeLoginResponse({}))
        self.client.post = AsyncMock(return_value=FakeLoginResponse(
            {"two_factor_required": True, "error_type": "two_factor_required",
             "two_factor_info": {"two_factor_identifier": "AWT456", "device_id": "dev-xyz"}},
            status_code=400,
        ))

        with self.assertRaises(TwoFactorRequired) as ctx:
            await bootstrap.login(self.extractor, self.login_config)

        self.assertEqual(ctx.exception.challenge.jazoest, "")


    async def test_encryptor_fallback_ua_on_missing_metadata(self):
        """When HTML and JS bundles lack metadata, refetch /login with metadata-friendly UA."""
        encryptor = ThreadsPasswordEncryptor(base_url="https://www.threads.com")
        client = AsyncMock()

        async def get_side_effect(url, **kwargs):
            resp = Mock()
            resp.status_code = 200
            resp.raise_for_status = Mock()
            if url == "https://www.threads.com/login":
                resp.text = '{"key_id":"79","public_key":"abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234"}'
            else:
                resp.text = "console.log('nothing here');"
            return resp

        client.get = AsyncMock(side_effect=get_side_effect)

        context = await encryptor._load_context(
            html="<html>no metadata</html>",
            js_urls=["https://cdn.example/bundle.js"],
            client=client,
        )

        self.assertIsNotNone(context)
        key_id, public_key = context
        self.assertEqual(key_id, 79)
        self.assertEqual(len(public_key), 64)
        self.assertEqual(
            client.get.call_args_list[-1].kwargs["headers"]["User-Agent"],
            PASSWORD_METADATA_USER_AGENT,
        )

    async def test_encryptor_fallback_ua_handles_http_error(self):
        encryptor = ThreadsPasswordEncryptor(base_url="https://www.threads.com")
        client = AsyncMock()

        async def get_side_effect(url, **kwargs):
            from httpx import HTTPStatusError
            resp = Mock()
            resp.status_code = 500
            resp.raise_for_status = Mock(side_effect=HTTPStatusError("error", request=Mock(), response=Mock(status_code=500)))
            if url == "https://www.threads.com/login":
                resp.text = ""
            else:
                resp.text = "console.log('nothing here');"
            return resp

        client.get = AsyncMock(side_effect=get_side_effect)

        context = await encryptor._load_context(
            html="<html>no metadata</html>",
            js_urls=["https://cdn.example/bundle.js"],
            client=client,
        )

        self.assertIsNone(context)


class EncryptorTests(unittest.TestCase):
    def test_parse_context_finds_key_id_and_public_key(self):
        html = '{"public_key":"abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234","key_id":42}'
        result = ThreadsPasswordEncryptor._parse_context(html)

        self.assertIsNotNone(result)
        key_id, public_key = result
        self.assertEqual(key_id, 42)
        self.assertEqual(len(public_key), 64)

    def test_parse_context_reversed_order(self):
        html = '{"key_id":7,"public_key":"abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234"}'
        result = ThreadsPasswordEncryptor._parse_context(html)

        self.assertIsNotNone(result)
        key_id, public_key = result
        self.assertEqual(key_id, 7)

    def test_parse_context_accepts_quoted_key_id(self):
        html = '["InstagramPasswordEncryption",[],{"key_id":"79","public_key":"abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234","version":"10"}]'
        result = ThreadsPasswordEncryptor._parse_context(html)

        self.assertIsNotNone(result)
        key_id, public_key = result
        self.assertEqual(key_id, 79)
        self.assertEqual(len(public_key), 64)

    def test_parse_context_no_match_returns_none(self):
        result = ThreadsPasswordEncryptor._parse_context("var x = 1;")
        self.assertIsNone(result)

    def test_encrypt_with_context_requires_crypto_deps(self):
        with patch.dict("sys.modules", {"cryptography": None}):
            with self.assertRaises(PasswordEncryptionUnavailable):
                ThreadsPasswordEncryptor._encrypt_with_context(
                    "password",
                    context=(1, "abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234abcd1234"),
                )


if __name__ == "__main__":
    unittest.main()
