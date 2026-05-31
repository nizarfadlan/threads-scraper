import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from threadsapi.bootstrap import BootstrapResult
from threadsapi.client import ThreadsScraper
from threadsapi.config import LoginConfig, ScraperConfig
from threadsapi.exceptions import BootstrapError, TwoFactorRequired
from threadsapi.session import TokenStore
from threadsapi.web_auth import TwoFactorChallenge


class ClientBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_reuses_persisted_session_without_fetching_bootstrap(self):
        tokens = TokenStore(
            lsd="persisted",
            fetched_at=time.time(),
            feed_pagination_variables={"after": "cursor"},
        )

        scraper = ThreadsScraper(session_path="session.json")
        scraper._persistent_bootstrap.load = Mock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["https://cdn/persisted.js"], source="session")
        )
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock()
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded_tokens, js_urls = await scraper._bootstrap_tokens()

        self.assertIs(loaded_tokens, tokens)
        self.assertEqual(js_urls, ["https://cdn/persisted.js"])
        scraper._http_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        scraper._persistent_bootstrap.load.assert_called_once()
        await scraper.close()

    async def test_auto_falls_back_to_browser_when_http_is_incomplete(self):
        http_tokens = TokenStore(lsd="http", fetched_at=1.0)
        browser_tokens = TokenStore(
            lsd="browser",
            fetched_at=2.0,
            feed_pagination_variables={"after": "cursor"},
        )

        scraper = ThreadsScraper(bootstrap_strategy="auto")
        scraper._persistent_bootstrap = None
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock(
            return_value=BootstrapResult(tokens=http_tokens, js_urls=["https://cdn/http.js"], source="http")
        )
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock(
            return_value=BootstrapResult(tokens=browser_tokens, js_urls=["https://cdn/browser.js"], source="browser")
        )

        tokens, js_urls = await scraper._bootstrap_tokens()

        self.assertIs(tokens, browser_tokens)
        self.assertEqual(js_urls, ["https://cdn/browser.js"])
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_awaited_once()
        await scraper.close()

    async def test_http_strategy_keeps_incomplete_http_bootstrap(self):
        http_tokens = TokenStore(lsd="http", fetched_at=1.0)

        scraper = ThreadsScraper(bootstrap_strategy="http")
        scraper._persistent_bootstrap = None
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock(
            return_value=BootstrapResult(tokens=http_tokens, js_urls=["https://cdn/http.js"], source="http")
        )
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        tokens, js_urls = await scraper._bootstrap_tokens()

        self.assertIs(tokens, http_tokens)
        self.assertEqual(js_urls, ["https://cdn/http.js"])
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_http_strategy_raises_when_http_bootstrap_fails(self):
        scraper = ThreadsScraper(bootstrap_strategy="http")
        scraper._persistent_bootstrap = None
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock(
            side_effect=BootstrapError("http bootstrap failed: boom")
        )
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        with self.assertRaises(BootstrapError):
            await scraper._bootstrap_tokens()

        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_browser_bootstrap_receives_headless_setting(self):
        scraper = ThreadsScraper(browser_headless=False)

        self.assertFalse(scraper._browser_bootstrap._headless)
        await scraper.close()

    async def test_runtime_headers_fill_optional_app_ids(self):
        scraper = ThreadsScraper(config=ScraperConfig(app_id=None, asbd_id=None))
        tokens = TokenStore(
            lsd="browser-lsd",
            feed_pagination_headers={
                "x-ig-app-id": "runtime-app",
                "x-asbd-id": "runtime-asbd",
            },
        )

        scraper._apply_runtime_tokens(tokens)

        self.assertEqual(scraper.app_id, "runtime-app")
        self.assertEqual(scraper.asbd_id, "runtime-asbd")
        await scraper.close()

    async def test_runtime_headers_do_not_replace_configured_app_ids(self):
        scraper = ThreadsScraper(config=ScraperConfig(app_id="configured-app", asbd_id="configured-asbd"))
        tokens = TokenStore(
            lsd="browser-lsd",
            feed_pagination_headers={
                "x-ig-app-id": "runtime-app",
                "x-asbd-id": "runtime-asbd",
            },
        )

        scraper._apply_runtime_tokens(tokens)

        self.assertEqual(scraper.app_id, "configured-app")
        self.assertEqual(scraper.asbd_id, "configured-asbd")
        await scraper.close()

    def test_country_normalization_accepts_world_and_iso_codes(self):
        self.assertIsNone(ThreadsScraper._normalize_country(None))
        self.assertIsNone(ThreadsScraper._normalize_country("world"))
        self.assertEqual(ThreadsScraper._normalize_country("id"), "ID")
        self.assertEqual(ThreadsScraper._normalize_country(" GB "), "GB")

    def test_country_normalization_rejects_invalid_iso_codes(self):
        for country in ("ZZ", "UK", "IDN", "1D"):
            with self.subTest(country=country):
                with self.assertRaisesRegex(ValueError, "ISO 3166-1 alpha-2"):
                    ThreadsScraper._normalize_country(country)


class DirectLoginBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_strategy_invokes_direct_login_skipping_browser(self):
        tokens = TokenStore(
            lsd="direct-lsd",
            av="123",
            fetched_at=time.time(),
            mode="authenticated",
            cookies={"sessionid": "secret"},
        )

        config = ScraperConfig(
            auth_strategy="direct",
            bootstrap_strategy="auto",
            login=LoginConfig(username="alice", password="pw"),
        )
        scraper = ThreadsScraper(config=config)
        scraper._persistent_bootstrap = None
        scraper._direct_web_login.login = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["bundle.js"], source="direct_login")
        )
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock()
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded, js_urls = await scraper._bootstrap_tokens()

        self.assertIs(loaded, tokens)
        self.assertEqual(js_urls, ["bundle.js"])
        scraper._direct_web_login.login.assert_awaited_once()
        scraper._http_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_login_constructor_params_infer_direct_strategy(self):
        tokens = TokenStore(
            lsd="param-lsd",
            av="123",
            fetched_at=time.time(),
            mode="authenticated",
            cookies={"sessionid": "secret"},
        )

        scraper = ThreadsScraper(
            bootstrap_strategy="auto",
            login_username="alice",
            login_password="pw",
        )
        scraper._persistent_bootstrap = None
        scraper._direct_web_login.login = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["bundle.js"], source="direct_login")
        )
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock()
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded, _ = await scraper._bootstrap_tokens()

        self.assertIs(loaded, tokens)
        self.assertEqual(scraper.auth_strategy, "direct")
        scraper._direct_web_login.login.assert_awaited_once()
        scraper._http_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_direct_login_ignores_persisted_anonymous_session(self):
        persisted_tokens = TokenStore(
            lsd="persisted-anon",
            fetched_at=time.time(),
            feed_pagination_variables={"after": "cursor"},
            mode="anonymous",
        )
        direct_tokens = TokenStore(
            lsd="direct-lsd",
            av="123",
            fetched_at=time.time(),
            mode="authenticated",
            cookies={"sessionid": "secret"},
        )

        scraper = ThreadsScraper(
            session_path="session.json",
            login_username="alice",
            login_password="pw",
        )
        scraper._persistent_bootstrap.load = Mock(
            return_value=BootstrapResult(tokens=persisted_tokens, js_urls=["anon.js"], source="session")
        )
        scraper._direct_web_login.login = AsyncMock(
            return_value=BootstrapResult(tokens=direct_tokens, js_urls=["direct.js"], source="direct_login")
        )
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock()
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded, js_urls = await scraper._bootstrap_tokens()

        self.assertIs(loaded, direct_tokens)
        self.assertEqual(js_urls, ["direct.js"])
        scraper._direct_web_login.login.assert_awaited_once()
        scraper._http_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        scraper._browser_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_auto_auth_strategy_with_login_uses_direct(self):
        tokens = TokenStore(
            lsd="auto-lsd",
            av="123",
            fetched_at=time.time(),
            mode="authenticated",
        )

        config = ScraperConfig(
            auth_strategy="auto",
            bootstrap_strategy="auto",
            login=LoginConfig(username="alice", password="pw"),
        )
        scraper = ThreadsScraper(config=config)
        scraper._persistent_bootstrap = None
        scraper._direct_web_login.login = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["bundle.js"], source="direct_login")
        )
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock()
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded, _ = await scraper._bootstrap_tokens()

        self.assertIs(loaded, tokens)
        scraper._direct_web_login.login.assert_awaited_once()
        scraper._http_bootstrap.fetch_tokens_and_bundles.assert_not_called()
        await scraper.close()

    async def test_authenticated_without_login_falls_through_to_http_bootstrap(self):
        tokens = TokenStore(
            lsd="http-lsd",
            av="0",
            feed_pagination_variables={"after": "cursor"},
        )

        config = ScraperConfig(mode="authenticated", auth_strategy="auto")
        scraper = ThreadsScraper(config=config)
        scraper._persistent_bootstrap = None
        scraper._http_bootstrap.fetch_tokens_and_bundles = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["http.js"], source="http")
        )
        scraper._browser_bootstrap.fetch_tokens_and_bundles = AsyncMock()

        loaded, _ = await scraper._bootstrap_tokens()

        self.assertIs(loaded, tokens)
        await scraper.close()

    async def test_complete_two_factor_applies_tokens_and_persists(self):
        tokens = TokenStore(
            lsd="2fa-lsd",
            av="456",
            fetched_at=time.time(),
            mode="authenticated",
            cookies={"sessionid": "secret-2fa"},
        )

        config = ScraperConfig(
            auth_strategy="direct",
            login=LoginConfig(username="alice", password="pw"),
            session_path="session.json",
            persist_session=True,
        )
        scraper = ThreadsScraper(config=config)
        scraper._persistent_bootstrap = Mock()
        scraper._persistent_bootstrap.load = Mock(return_value=None)
        scraper._direct_web_login.complete_two_factor = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["bundle.js"], source="direct_login")
        )
        scraper._extract_doc_ids_from_bundles = AsyncMock()

        challenge = TwoFactorChallenge(
            identifier="AWT123",
            username="alice",
            device_id="dev-abc",
        )
        result = await scraper.complete_two_factor(challenge, "999999")

        self.assertIs(result, tokens)
        self.assertEqual(scraper.tokens.mode, "authenticated")
        scraper._direct_web_login.complete_two_factor.assert_awaited_once()
        scraper._extract_doc_ids_from_bundles.assert_awaited_once()
        scraper._persistent_bootstrap.save.assert_called_once()
        await scraper.close()

    async def test_strategy_refresh_uses_direct_login_for_authenticated(self):
        tokens = TokenStore(
            lsd="refresh-lsd",
            av="789",
            fetched_at=time.time(),
            mode="authenticated",
        )

        config = ScraperConfig(
            auth_strategy="direct",
            bootstrap_strategy="auto",
            login=LoginConfig(username="alice", password="pw"),
        )
        scraper = ThreadsScraper(config=config)
        scraper._persistent_bootstrap = Mock()
        scraper._persistent_bootstrap.load = Mock(return_value=None)
        scraper._direct_web_login.login = AsyncMock(
            return_value=BootstrapResult(tokens=tokens, js_urls=["refresh.js"], source="direct_login")
        )
        scraper._extract_doc_ids_from_bundles = AsyncMock()

        await scraper._strategy_refresh("expired")

        scraper._direct_web_login.login.assert_awaited_once()
        scraper._extract_doc_ids_from_bundles.assert_awaited_once()
        self.assertEqual(scraper.tokens.lsd, "refresh-lsd")
        await scraper.close()


if __name__ == "__main__":
    unittest.main()
