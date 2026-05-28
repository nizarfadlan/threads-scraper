import time
import unittest
from unittest.mock import AsyncMock, Mock

from threadsapi.bootstrap import BootstrapResult
from threadsapi.client import ThreadsScraper
from threadsapi.config import ScraperConfig
from threadsapi.exceptions import BootstrapError
from threadsapi.session import TokenStore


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


if __name__ == "__main__":
    unittest.main()
