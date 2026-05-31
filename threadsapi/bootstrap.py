from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import parse_qs

import httpx

from .exceptions import BootstrapError
from .session import JsonSessionStore, TokenStore

logger = logging.getLogger(__name__)


@dataclass
class BootstrapResult:
    tokens: TokenStore
    js_urls: list[str]
    source: str


class HtmlTokenExtractor(Protocol):
    def _extract_tokens(
        self,
        html: str,
        cookies: Any = None,
        captured_post_data: dict[str, str] | None = None,
        captured_feed_requests: list[dict[str, Any]] | None = None,
    ) -> TokenStore: ...

    def _extract_js_urls(self, html: str) -> list[str]: ...


class HttpBootstrap:
    """Bootstraps anonymous replay state from homepage HTML when available."""

    def __init__(self, client: httpx.AsyncClient, base_url: str):
        self._client = client
        self._base_url = base_url

    async def fetch_tokens_and_bundles(self, extractor: HtmlTokenExtractor) -> BootstrapResult:
        try:
            response = await self._client.get(self._base_url)
            response.raise_for_status()
            tokens = extractor._extract_tokens(response.text, dict(response.cookies))
            js_urls = extractor._extract_js_urls(response.text)
            return BootstrapResult(tokens=tokens, js_urls=js_urls, source="http")
        except Exception as error:
            raise BootstrapError(f"http bootstrap failed: {error}") from error


class BrowserBootstrap:
    """Bootstraps replay state by capturing feed requests in a browser session."""

    def __init__(
        self,
        base_url: str,
        headless: bool = True,
    ):
        self._base_url = base_url
        self._headless = headless

    async def fetch_tokens_and_bundles(self) -> BootstrapResult:
        try:
            return await self._capture_tokens_and_bundles(headless=self._headless)
        except asyncio.CancelledError:
            raise
        except BootstrapError:
            raise
        except Exception as error:
            raise BootstrapError(f"browser bootstrap failed: {error}") from error

    async def _capture_tokens_and_bundles(
        self,
        headless: bool,
    ) -> BootstrapResult:
        from scrapling import StealthyFetcher

        StealthyFetcher.configure(huge_tree=True)
        logger.info("[bundle] Fetching homepage")

        captured_post_data: dict[str, str] = {}
        captured_feed_requests: list[dict[str, Any]] = []
        skip_reasons = {"non_feed_name": 0, "no_variables": 0, "invalid_variables": 0}

        async def page_setup(page):
            def on_request(req):
                if "/graphql/query" not in req.url:
                    return

                body = req.post_data if isinstance(req.post_data, str) else ""
                parsed = parse_qs(body, keep_blank_values=True) if body else {}

                if not parsed:
                    query_part = req.url.split("?", 1)
                    if len(query_part) == 2:
                        parsed = parse_qs(query_part[1], keep_blank_values=True)

                if not parsed:
                    return

                for key, values in parsed.items():
                    if values and key not in captured_post_data and isinstance(values[0], str):
                        captured_post_data[key] = values[0]

                friendly_name = (parsed.get("fb_api_req_friendly_name") or [""])[0]
                if friendly_name != "BarcelonaLoggedOutFeedPaginationQuery":
                    skip_reasons["non_feed_name"] += 1
                    return

                variables_raw = (parsed.get("variables") or [""])[0]
                if not isinstance(variables_raw, str) or not variables_raw:
                    skip_reasons["no_variables"] += 1
                    return

                try:
                    variables = json.loads(variables_raw)
                except json.JSONDecodeError:
                    skip_reasons["invalid_variables"] += 1
                    return

                if not isinstance(variables, dict):
                    skip_reasons["invalid_variables"] += 1
                    return

                flat_params = {
                    key: values[0]
                    for key, values in parsed.items()
                    if values and isinstance(values[0], str)
                }

                captured_feed_requests.append({
                    "params": flat_params,
                    "headers": {
                        key.lower(): value
                        for key, value in req.headers.items()
                        if isinstance(value, str)
                    },
                    "variables": variables,
                    "after": variables.get("after"),
                })

            page.on("request", on_request)

        async def page_action(page):
            await page.wait_for_timeout(1800)
            for _ in range(8):
                await page.mouse.wheel(0, 1800)
                await page.wait_for_timeout(1400)

        page = await StealthyFetcher.async_fetch(
            self._base_url,
            headless=headless,
            network_idle=False,
            page_setup=page_setup,
            page_action=page_action,
            wait=2200,
        )

        logger.info(
            "[bundle] Capture stats: captured=%s skip_non_feed=%s skip_no_vars=%s skip_invalid_vars=%s",
            len(captured_feed_requests),
            skip_reasons["non_feed_name"],
            skip_reasons["no_variables"],
            skip_reasons["invalid_variables"],
        )

        if captured_feed_requests:
            sample_after = [req.get("after") for req in captured_feed_requests[:4]]
            logger.debug("[bundle] Sample after cursors: %s", sample_after)
        elif captured_post_data:
            logger.info(
                "[bundle] Feed request not captured yet; captured_post_data_keys=%s",
                sorted(captured_post_data.keys())[:12],
            )
        else:
            logger.warning("[bundle] No GraphQL payload captured; request shape may have changed")

        html = page.html_content
        tokens = self._extract_tokens(
            html,
            getattr(page, "cookies", {}),
            captured_post_data,
            captured_feed_requests,
        )
        js_urls = self._extract_js_urls(html)

        hydrated_edges = len(
            (tokens.hydrated_feed.get("data", {}).get("feedData", {}).get("edges") or [])
        )
        logger.info(
            "[bundle] Found %s JS bundles; cookies=%s dynamic=%s hydrated_edges=%s feed_seed=%s feed_pagination=%s captured=%s",
            len(js_urls),
            len(tokens.cookies),
            len(tokens.dynamic_params),
            hydrated_edges,
            bool(tokens.feed_seed_variables),
            bool(tokens.feed_pagination_variables),
            len(captured_feed_requests),
        )

        return BootstrapResult(tokens=tokens, js_urls=js_urls, source="browser")

    def _extract_tokens(
        self,
        html: str,
        cookies: dict | tuple | None = None,
        captured_post_data: dict[str, str] | None = None,
        captured_feed_requests: list[dict[str, Any]] | None = None,
    ) -> TokenStore:
        store = TokenStore(fetched_at=time.time())

        patterns = {
            "fb_dtsg": [
                r'"token"\s*:\s*"(NAfx[^"]+)"',
                r'fb_dtsg[^"]*"[^"]*"[^"]*"([^"]+)"',
            ],
            "lsd": [
                r'"LSD",\[\],\{"token"\s*:\s*"([^"]+)"\}',
                r'name="lsd"\s+value="([^"]+)"',
            ],
            "av": [
                r'"actorID"\s*:\s*"(\d+)"',
                r'"viewerID"\s*:\s*"(\d+)"',
            ],
            "rev": [
                r'"client_revision"\s*:\s*(\d+)',
                r'"__rev"\s*:\s*(\d+)',
            ],
            "hsi": [
                r'"hsi"\s*:\s*"(\d+)"',
            ],
            "hs": [
                r'"__hs"\s*:\s*"([^"]+)"',
            ],
            "s": [
                r'"__s"\s*:\s*"([^"]+)"',
            ],
            "spin_t": [
                r'"__spin_t"\s*:\s*(\d+)',
            ],
        }

        for field_name, pats in patterns.items():
            for pat in pats:
                match = re.search(pat, html)
                if match:
                    setattr(store, field_name, match.group(1))
                    break

        cookie_map: dict[str, str] = {}
        if isinstance(cookies, dict):
            for key, value in cookies.items():
                if isinstance(value, str):
                    cookie_map[key] = value
                elif isinstance(value, dict):
                    name = value.get("name")
                    raw_value = value.get("value")
                    if isinstance(name, str) and isinstance(raw_value, str):
                        cookie_map[name] = raw_value
        elif isinstance(cookies, tuple):
            for item in cookies:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                raw_value = item.get("value")
                if isinstance(name, str) and isinstance(raw_value, str):
                    cookie_map[name] = raw_value

        store.cookies = cookie_map
        if cookie_map.get("sessionid") or cookie_map.get("ds_user_id"):
            store.mode = "authenticated"
        store.csrf_token = cookie_map.get("csrftoken", "")
        if not store.fb_dtsg:
            store.fb_dtsg = store.csrf_token

        hydrated = self._extract_hydrated_feed(html)
        if hydrated:
            store.hydrated_feed = hydrated

        if captured_feed_requests:
            seed_request = next(
                (req for req in captured_feed_requests if req.get("after") in (None, "", "null")),
                None,
            )
            pagination_request = next(
                (req for req in captured_feed_requests if req.get("after") not in (None, "", "null")),
                None,
            )
            allow_query_params = {
                "__req", "__comet_req", "__crn", "dpr", "__ccg", "__rev", "__s",
                "__hsi", "__dyn", "__csr", "__hsdp", "__hblp", "__sjsp", "__hs",
                "__spin_r", "__spin_b", "__spin_t",
            }

            def pick_request_params(source: dict[str, str]) -> dict[str, str]:
                return {
                    key: value
                    for key, value in source.items()
                    if key in allow_query_params and isinstance(value, str) and value
                }

            def pick_request_headers(source: dict[str, str]) -> dict[str, str]:
                allow_headers = {
                    "x-asbd-id", "x-bloks-version-id", "x-csrftoken", "x-fb-friendly-name",
                    "x-fb-lsd", "x-ig-app-id", "x-logged-out-threads-migrated-request",
                    "x-root-field-name", "x-web-session-id", "sec-ch-prefers-color-scheme",
                    "sec-ch-ua", "sec-ch-ua-full-version-list", "sec-ch-ua-mobile",
                    "sec-ch-ua-model", "sec-ch-ua-platform", "sec-ch-ua-platform-version",
                }
                return {
                    key: value
                    for key, value in source.items()
                    if key in allow_headers and isinstance(value, str) and value
                }

            if seed_request:
                store.feed_seed_params = pick_request_params(seed_request.get("params", {}))
                store.feed_seed_headers = pick_request_headers(seed_request.get("headers", {}))
                store.feed_seed_variables = copy.deepcopy(seed_request.get("variables", {}))

            if pagination_request:
                store.feed_pagination_params = pick_request_params(pagination_request.get("params", {}))
                store.feed_pagination_headers = pick_request_headers(pagination_request.get("headers", {}))
                store.feed_pagination_variables = copy.deepcopy(pagination_request.get("variables", {}))

        source_dynamic_params = (
            store.feed_pagination_params
            or store.feed_seed_params
            or captured_post_data
            or {}
        )
        if source_dynamic_params:
            allow_dynamic = {
                "__req", "__hs", "dpr", "__ccg", "__rev", "__s", "__hsi",
                "__dyn", "__csr", "__hsdp", "__hblp", "__sjsp", "__comet_req",
                "__spin_r", "__spin_b", "__spin_t", "__crn",
            }
            store.dynamic_params = {
                key: value
                for key, value in source_dynamic_params.items()
                if key in allow_dynamic and isinstance(value, str) and value
            }
            store.dynamic_params.setdefault("dpr", "2")
            store.dynamic_params.setdefault("__ccg", "UNKNOWN")

        return store

    @staticmethod
    def _extract_hydrated_feed(html: str) -> dict[str, Any]:
        marker = '"feedData":{'
        idx = html.find(marker)
        if idx < 0:
            return {}

        start = html.rfind('{', 0, idx)
        if start < 0:
            return {}

        depth = 0
        in_str = False
        escape = False
        end = -1
        for i in range(start, len(html)):
            ch = html[i]
            if in_str:
                if escape:
                    escape = False
                elif ch == '\\':
                    escape = True
                elif ch == '"':
                    in_str = False
                continue

            if ch == '"':
                in_str = True
            elif ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break

        if end < 0:
            return {}

        snippet = html[start:end]
        try:
            payload = json.loads(snippet)
        except json.JSONDecodeError:
            return {}

        if isinstance(payload, dict) and "feedData" in payload:
            return {"data": payload, "status": "ok"}

        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and "feedData" in data:
            return {"data": data, "status": "ok"}
        return {}

    @staticmethod
    def _extract_js_urls(html: str) -> list[str]:
        urls = re.findall(
            r'src="(https://static\.cdninstagram\.com/[^"]+\.js[^"]*)"',
            html,
        )
        priority = [url for url in urls if any(token in url for token in ["barcelona", "main", "vendor"])]
        rest = [url for url in urls if url not in priority]
        return priority + rest


class PersistentBootstrap:
    """Loads previously saved local session state."""

    def __init__(self, store: JsonSessionStore):
        self._store = store

    def load(self) -> BootstrapResult | None:
        tokens = self._store.load()
        if tokens is None:
            return None
        return BootstrapResult(tokens=tokens, js_urls=[], source="session")

    def save(self, tokens: TokenStore) -> None:
        self._store.save(tokens)
