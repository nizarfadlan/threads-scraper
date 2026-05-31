from __future__ import annotations

import asyncio
import copy
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import pycountry

from .bootstrap import BrowserBootstrap, HttpBootstrap, PersistentBootstrap
from .exceptions import BootstrapError, TransportError
from .config import (
    DEFAULT_BASE_URL,
    DEFAULT_GRAPHQL_URL,
    DEFAULT_USER_AGENT,
    LoginConfig,
    ScraperConfig,
)
from .web_auth import DirectWebLoginBootstrap, TwoFactorChallenge
from .parsers import ThreadsParsers
from .registry import QueryRegistry
from .session import JsonSessionStore, TokenStore
from .transport import GraphQLTransport, RefreshReason

logger = logging.getLogger(__name__)


class ThreadsScraper:
    def __init__(
        self,
        concurrent: int = 3,
        mode: str = "anonymous",
        bootstrap_strategy: str = "auto",
        session_path: Optional[str] = None,
        persist_session: bool = False,
        base_url: str = DEFAULT_BASE_URL,
        graphql_url: str = DEFAULT_GRAPHQL_URL,
        app_id: str | None = None,
        asbd_id: str | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout_seconds: float = 30,
        browser_headless: bool = True,
        auth_strategy: str = "session",
        login_username: str | None = None,
        login_password: str | None = None,
        login_two_factor_code: str | None = None,
        config: ScraperConfig | None = None,
    ):
        login = None
        if login_username or login_password or login_two_factor_code:
            login = LoginConfig(
                username=login_username,
                password=login_password,
                two_factor_code=login_two_factor_code,
            )
        self.config = config or ScraperConfig(
            concurrent=concurrent,
            mode=mode,
            bootstrap_strategy=bootstrap_strategy,
            auth_strategy=auth_strategy,
            login=login,
            session_path=session_path,
            persist_session=persist_session,
            browser_headless=browser_headless,
            base_url=base_url,
            graphql_url=graphql_url,
            app_id=app_id,
            asbd_id=asbd_id,
            user_agent=user_agent,
            timeout_seconds=timeout_seconds,
        )

        self.base_url = self.config.base_url
        self.graphql_url = self.config.graphql_url
        self.app_id = self.config.app_id
        self.asbd_id = self.config.asbd_id

        self.registry = QueryRegistry()
        self.tokens = TokenStore(mode=self.config.mode)
        self.concurrent = self.config.concurrent
        self.bootstrap_strategy = self.config.bootstrap_strategy
        self.auth_strategy = self.config.auth_strategy
        self.session_path = self.config.session_path
        self.persist_session = self.config.persist_session
        self.browser_headless = self.config.browser_headless

        self._session_store = JsonSessionStore(self.session_path) if self.session_path else None
        self._persistent_bootstrap = (
            PersistentBootstrap(self._session_store) if self._session_store else None
        )
        self._semaphore = asyncio.Semaphore(self.concurrent)

        headers_base = {
            "User-Agent": self.config.user_agent,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }
        if self.app_id:
            headers_base["X-IG-App-ID"] = self.app_id
        if self.asbd_id:
            headers_base["X-ASBD-ID"] = self.asbd_id

        self._client = httpx.AsyncClient(
            headers=headers_base,
            timeout=self.config.timeout_seconds,
            follow_redirects=True,
        )

        self._http_bootstrap = HttpBootstrap(self._client, self.base_url)
        self._direct_web_login = DirectWebLoginBootstrap(
            client=self._client,
            base_url=self.base_url,
            app_id=self.app_id,
            asbd_id=self.asbd_id,
        )
        self._browser_bootstrap = BrowserBootstrap(
            self.base_url,
            headless=self.browser_headless,
        )
        self._parsers = ThreadsParsers(base_url=self.base_url)
        self._transport = GraphQLTransport(
            client=self._client,
            registry=self.registry,
            tokens=self.tokens,
            graphql_url=self.graphql_url,
            semaphore=self._semaphore,
            refresh_callback=self._strategy_refresh,
            app_id=self.app_id,
            asbd_id=self.asbd_id,
            base_url=self.base_url,
            retry_policy=self.config.retry,
        )

    def _persist_tokens(self) -> None:
        if self.persist_session and self._persistent_bootstrap:
            self._persistent_bootstrap.save(self.tokens)

    @staticmethod
    def _supports_http_bootstrap(tokens: TokenStore) -> bool:
        return tokens.has_replay_state

    def _apply_runtime_tokens(self, tokens: TokenStore) -> None:
        self.tokens = tokens
        self._transport.apply_runtime_tokens(tokens)
        self.app_id = self._transport.app_id
        self.asbd_id = self._transport.asbd_id

    async def _bootstrap_tokens(self) -> tuple[TokenStore, list[str]]:
        strategy = self.bootstrap_strategy.strip().lower()
        auth_strategy = self.auth_strategy.strip().lower()
        direct_login_requested = auth_strategy in {"direct", "auto"} and self.config.login

        if self._persistent_bootstrap:
            persisted = self._persistent_bootstrap.load()
            if persisted and persisted.tokens.is_fresh and persisted.tokens.has_replay_state:
                if not direct_login_requested or persisted.tokens.mode == "authenticated":
                    logger.info("[bootstrap] Using local JSON session state")
                    return persisted.tokens, persisted.js_urls
                logger.info("[bootstrap] Ignoring anonymous session for direct login")

        if direct_login_requested:
            result = await self._direct_web_login.login(self._browser_bootstrap, self.config.login)
            logger.info("[bootstrap] Using direct web login")
            return result.tokens, result.js_urls

        if auth_strategy == "direct":
            raise BootstrapError("direct auth requires login config")

        if strategy in {"auto", "http"}:
            try:
                result = await self._http_bootstrap.fetch_tokens_and_bundles(self._browser_bootstrap)
                if strategy == "http" or self._supports_http_bootstrap(result.tokens):
                    logger.info("[bootstrap] Using lightweight HTTP bootstrap")
                    return result.tokens, result.js_urls
                logger.info("[bootstrap] HTTP bootstrap incomplete; falling back to browser bootstrap")
            except BootstrapError as error:
                if strategy == "http":
                    raise
                logger.info("[bootstrap] HTTP bootstrap failed (%s); falling back to browser", error)

        result = await self._browser_bootstrap.fetch_tokens_and_bundles()
        logger.info("[bootstrap] Using browser bootstrap")
        return result.tokens, result.js_urls

    async def init(self):
        await self._refresh_tokens_and_docs(force_refresh=False)

    async def _refresh_tokens_and_docs(self, force_refresh: bool = True):
        if not force_refresh and self.tokens.is_fresh and self.tokens.has_replay_state:
            self._apply_runtime_tokens(self.tokens)
            return

        tokens, js_urls = await self._bootstrap_tokens()
        self._apply_runtime_tokens(tokens)
        await self._extract_doc_ids_from_bundles(js_urls)

        if not self.tokens.fetched_at:
            self.tokens.fetched_at = time.time()
        self._persist_tokens()

    async def _strategy_refresh(self, reason: RefreshReason) -> None:
        strategy = self.bootstrap_strategy.strip().lower()
        auth_strategy = self.auth_strategy.strip().lower()

        if auth_strategy in {"direct", "auto"} and self.config.login:
            result = await self._direct_web_login.login(self._browser_bootstrap, self.config.login)
            self._apply_runtime_tokens(result.tokens)
            await self._extract_doc_ids_from_bundles(result.js_urls)
            self._persist_tokens()
            return

        if strategy == "browser":
            result = await self._browser_bootstrap.fetch_tokens_and_bundles()
            self._apply_runtime_tokens(result.tokens)
            await self._extract_doc_ids_from_bundles(result.js_urls)
            self._persist_tokens()
            return

        if strategy == "http":
            result = await self._http_bootstrap.fetch_tokens_and_bundles(self._browser_bootstrap)
            self._apply_runtime_tokens(result.tokens)
            await self._extract_doc_ids_from_bundles(result.js_urls)
            self._persist_tokens()
            return

        # auto: HTTP first, browser fallback
        try:
            result = await self._http_bootstrap.fetch_tokens_and_bundles(self._browser_bootstrap)
            if self._supports_http_bootstrap(result.tokens):
                self._apply_runtime_tokens(result.tokens)
                await self._extract_doc_ids_from_bundles(result.js_urls)
                self._persist_tokens()
                return
            logger.info("[refresh] HTTP refresh incomplete; falling back to browser")
        except BootstrapError:
            logger.info("[refresh] HTTP refresh failed; falling back to browser")

        result = await self._browser_bootstrap.fetch_tokens_and_bundles()
        self._apply_runtime_tokens(result.tokens)
        await self._extract_doc_ids_from_bundles(result.js_urls)
        self._persist_tokens()

    async def _extract_doc_ids_from_bundles(self, js_urls: list[str]):
        await self._transport.extract_doc_ids_from_bundles(js_urls)

    async def complete_two_factor(
        self,
        challenge: TwoFactorChallenge,
        code: str,
    ) -> TokenStore:
        result = await self._direct_web_login.complete_two_factor(
            self._browser_bootstrap,
            challenge,
            code,
            self.config.login,
        )
        self._apply_runtime_tokens(result.tokens)
        await self._extract_doc_ids_from_bundles(result.js_urls)
        if not self.tokens.fetched_at:
            self.tokens.fetched_at = time.time()
        self._persist_tokens()
        return self.tokens

    @staticmethod
    def _error_messages(response: dict) -> list[str]:
        return GraphQLTransport.error_messages(response)

    @staticmethod
    def _decode_gql_response(response: httpx.Response) -> dict:
        return GraphQLTransport.decode_gql_response(response)

    async def _gql_request(
        self,
        query_key: str,
        friendly_name: str,
        variables: dict,
        retry: int | None = None,
        request_params: Optional[dict[str, str]] = None,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict:
        return await self._transport.gql_request(
            query_key=query_key,
            friendly_name=friendly_name,
            variables=variables,
            retry=retry,
            request_params=request_params,
            request_headers=request_headers,
        )

    @staticmethod
    def _normalize_country(country: Optional[str]) -> Optional[str]:
        if country is None or country.strip().lower() == "world":
            return None

        value = country.strip().upper()
        if pycountry.countries.get(alpha_2=value) is None:
            raise ValueError(f'invalid ISO 3166-1 alpha-2 country code: {value!r}')
        return value

    def _apply_feed_country(self, variables: dict[str, Any], country: Optional[str]) -> None:
        country_code = self._normalize_country(country)
        if country_code:
            variables["specified_country"] = country_code
        else:
            variables.pop("specified_country", None)

    def _manual_feed_variables(
        self,
        cursor: Optional[str],
        first: int,
        country: Optional[str],
    ) -> dict[str, Any]:
        variables: dict[str, Any] = {
            "after": cursor,
            "before": None,
            "data": {
                "feed_view_info": "[]",
                "pagination_source": "text_post_feed_threads",
                "reason": "pagination" if cursor else "cold_start",
            },
            "first": first,
            "last": None,
            "sort_by": None,
            "variant": "for_you",
            "injected_media_ids": None,
            "__relay_internal__pv__BarcelonaIsLoggedInrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasMessagingrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasCommunitiesrelayprovider": True,
            "__relay_internal__pv__BarcelonaOptionalCookiesEnabledrelayprovider": True,
            "__relay_internal__pv__BarcelonaShouldShowFediverseM075Featuresrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasDearAlgoConsumptionrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasEventBadgerelayprovider": False,
            "__relay_internal__pv__BarcelonaGenAIRepliesEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsSearchDiscoveryEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasGameScoreSharerelayprovider": True,
            "__relay_internal__pv__BarcelonaHasPublicViewCountCardrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasCommunityEntityCardrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasScorecardCommunityrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasMusicrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasNewspaperLinkStylerelayprovider": False,
            "__relay_internal__pv__BarcelonaHasGhostPostEmojiActivationrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasDearAlgoWebProductionrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsCrawlerrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasCommunityTopContributorsrelayprovider": False,
            "__relay_internal__pv__BarcelonaCanSeeSponsoredContentrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsInternalUserrelayprovider": False,
        }
        self._apply_feed_country(variables, country)
        return variables

    async def fetch_feed(
        self,
        cursor: Optional[str] = None,
        first: int = 10,
        country: Optional[str] = "ID",
    ) -> dict:
        country_code = self._normalize_country(country)
        request_params: dict[str, str] = {}
        request_headers: dict[str, str] = {}
        template_country: Optional[str] = None

        if cursor is None and self.tokens.feed_seed_variables:
            variables = copy.deepcopy(self.tokens.feed_seed_variables)
            request_params = self.tokens.feed_seed_params
            request_headers = self.tokens.feed_seed_headers
            template_country = variables.get("specified_country")
        elif self.tokens.feed_pagination_variables:
            variables = copy.deepcopy(self.tokens.feed_pagination_variables)
            request_params = self.tokens.feed_pagination_params
            request_headers = self.tokens.feed_pagination_headers
            template_country = variables.get("specified_country")
        elif cursor is None and self.tokens.hydrated_feed and country_code == "ID":
            return self.tokens.hydrated_feed
        else:
            variables = self._manual_feed_variables(cursor, first, country)

        variables["after"] = cursor
        variables["first"] = first
        variables["last"] = None
        self._apply_feed_country(variables, country)

        data = await self._gql_request(
            query_key="feed_logged_out",
            friendly_name="BarcelonaLoggedOutFeedPaginationQuery",
            variables=variables,
            request_params=request_params,
            request_headers=request_headers,
        )

        root = data.get("data") or {}
        feed_data = root.get("feedData") or root.get("data", {}).get("feedData") or {}
        if (
            cursor is None
            and not feed_data.get("edges")
            and self.tokens.hydrated_feed
            and country_code == template_country
        ):
            logger.info("[feed] Seed GraphQL returned empty edges; using hydrated feed fallback")
            return self.tokens.hydrated_feed

        return data

    @staticmethod
    def _post_detail_variables(post_id: str, sort_order: str = "TOP") -> dict[str, Any]:
        return {
            "postID": post_id,
            "sort_order": sort_order,
            "__relay_internal__pv__BarcelonaIsLoggedInrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasPostAuthorNotifControlsrelayprovider": True,
            "__relay_internal__pv__BarcelonaShouldShowFediverseM1Featuresrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasInlineReplyComposerrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasDearAlgoConsumptionrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasEventBadgerelayprovider": False,
            "__relay_internal__pv__BarcelonaGenAIRepliesEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsSearchDiscoveryEnabledrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasCommunitiesrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasGameScoreSharerelayprovider": True,
            "__relay_internal__pv__BarcelonaHasPublicViewCountCardrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasCommunityEntityCardrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasScorecardCommunityrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasMusicrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasNewspaperLinkStylerelayprovider": False,
            "__relay_internal__pv__BarcelonaHasMessagingrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasGhostPostEmojiActivationrelayprovider": False,
            "__relay_internal__pv__BarcelonaOptionalCookiesEnabledrelayprovider": True,
            "__relay_internal__pv__BarcelonaHasDearAlgoWebProductionrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsCrawlerrelayprovider": False,
            "__relay_internal__pv__BarcelonaHasCommunityTopContributorsrelayprovider": False,
            "__relay_internal__pv__BarcelonaCanSeeSponsoredContentrelayprovider": False,
            "__relay_internal__pv__BarcelonaShouldShowFediverseM075Featuresrelayprovider": False,
            "__relay_internal__pv__BarcelonaIsInternalUserrelayprovider": False,
        }

    async def fetch_post_detail(self, post_id: str, sort_order: str = "TOP") -> dict:
        return await self._gql_request(
            query_key="post_detail",
            friendly_name="BarcelonaPostPageDirectQuery",
            variables=self._post_detail_variables(post_id, sort_order=sort_order),
        )

    def parse_detail_thread_posts(self, data: dict, root_post_id: str) -> list[dict]:
        return self._parsers.parse_detail_thread_posts(data, root_post_id)

    async def expand_full_thread(self, post: dict) -> list[dict]:
        post_id = post.get("id") or post.get("post_id")
        if not post_id:
            return [post]

        detail = await self.fetch_post_detail(str(post_id))
        expanded = self.parse_detail_thread_posts(detail, str(post_id))
        if not expanded:
            return [post]
        return expanded

    async def search_accounts(
        self,
        query: str,
        first: int = 10,
        fetch_friendship: bool = False,
        hide_private: bool = False,
    ) -> list[dict]:
        variables = {
            "query": query,
            "first": first,
            "should_fetch_ig_inactive_on_text_app": None,
            "should_fetch_friendship_status": fetch_friendship,
            "should_fetch_fediverse_profiles": True,
            "hide_unconnected_private": hide_private,
            "__relay_internal__pv__BarcelonaIsLoggedInrelayprovider": True,
            "__relay_internal__pv__BarcelonaIsCrawlerrelayprovider": False,
        }

        data = await self._gql_request(
            query_key="search_accounts",
            friendly_name="useBarcelonaAccountSearchGraphQLDataSourceQuery",
            variables=variables,
        )
        return self._parsers.parse_search_accounts(data)

    async def search_accounts_multi(
        self,
        queries: list[str],
        first: int = 10,
        delay: float = 0.3,
    ) -> dict[str, list[dict]]:
        async def _search_with_delay(query: str, index: int):
            if delay and index > 0:
                await asyncio.sleep(delay * index)
            return query, await self.search_accounts(query, first=first)

        tasks = [_search_with_delay(query, index) for index, query in enumerate(queries)]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        output: dict[str, list[dict]] = {}
        for item in results:
            if isinstance(item, Exception):
                logger.warning("[search] query task failed: %s", item)
                continue
            query, users = item
            output[query] = users
        return output

    async def fetch_post_counts(self, post_ids: list[str]) -> dict[str, dict]:
        results: dict[str, dict] = {}
        tasks = []

        for chunk in self._chunks(post_ids, 50):
            tasks.append(self._fetch_counts_chunk(chunk))

        chunks_results = await asyncio.gather(*tasks, return_exceptions=True)

        for chunk_result in chunks_results:
            if isinstance(chunk_result, dict):
                results.update(chunk_result)

        return results

    async def _fetch_counts_chunk(self, post_ids: list[str]) -> dict[str, dict]:
        data = await self._gql_request(
            query_key="post_counts",
            friendly_name="useBarcelonaBatchedDynamicPostCountsSubscriptionQuery",
            variables={"post_ids": post_ids},
        )

        posts_raw = (
            data.get("data", {})
            .get("data", {})
            .get("posts", [])
        )

        result = {}
        for post in posts_raw:
            pk = post.get("pk")
            info = post.get("text_post_app_info", {})
            result[pk] = {
                "likes": post.get("like_count", 0),
                "replies": info.get("direct_reply_count", 0),
                "reposts": info.get("repost_count", 0),
                "reshares": info.get("reshare_count", 0),
                "quotes": info.get("quote_count", 0),
            }
        return result

    async def crawl_pages(
        self,
        pages: Optional[int] = None,
        first_per_page: int = 10,
        enrich_counts: bool = True,
        country: Optional[str] = "ID",
        refresh_cycles: int = 1,
        include_full_thread: bool = True,
    ) -> list[dict]:
        all_posts: list[dict] = []
        seen_item_keys: set[str] = set()
        max_pages = pages if pages and pages > 0 else None
        total_cycles = refresh_cycles if refresh_cycles and refresh_cycles > 0 else 1
        normalized_country = self._normalize_country(country) or "world"

        logger.info(
            "[crawl] Starting %s pages x %s cycle(s)",
            "unlimited" if max_pages is None else max_pages,
            total_cycles,
        )

        for cycle_no in range(1, total_cycles + 1):
            if cycle_no > 1:
                logger.info("[crawl] Refresh cycle %s/%s: reseeding homepage", cycle_no, total_cycles)
                await self._refresh_tokens_and_docs()
                self.tokens.bump_refresh_nonce()

            page_no = 1
            cursor: Optional[str] = None
            seen_cursors: set[str] = set()

            while True:
                try:
                    data = await self.fetch_feed(cursor=cursor, first=first_per_page, country=country)
                except TransportError as error:
                    if "execution error" in str(error).lower():
                        logger.info("[crawl] Country %s not supported by server; returning empty", normalized_country)
                        return all_posts
                    raise
                posts = self.parse_posts(data)
                next_cursor = self.get_next_cursor(data)
                scraped_at = datetime.now(timezone.utc).isoformat()

                added_now = 0
                for position, post in enumerate(posts, start=1):
                    expanded_posts = [post]
                    if include_full_thread and (post.get("thread_item_total") or 1) <= 1:
                        try:
                            expanded_posts = await self.expand_full_thread(post)
                        except Exception as error:
                            logger.warning("[detail] expand failed for post %s: %s", post.get("id"), error)
                            expanded_posts = [post]

                    for expanded_post in expanded_posts:
                        expanded_post["crawl"] = {
                            "country": normalized_country,
                            "page_number": page_no,
                            "refresh_cycle": cycle_no,
                            "position_in_page": position,
                            "scraped_at": scraped_at,
                            "refresh_key": self.tokens.refresh_key,
                        }

                        item_key = (
                            (expanded_post.get("thread") or {}).get("item_key")
                            or expanded_post.get("id")
                            or expanded_post.get("url")
                        )
                        if not item_key or item_key in seen_item_keys:
                            continue
                        seen_item_keys.add(item_key)
                        all_posts.append(expanded_post)
                        added_now += 1

                    if include_full_thread and len(expanded_posts) > 1:
                        logger.info(
                            "[detail] Post %s expanded to %s same-author parts",
                            post.get("id"),
                            len(expanded_posts),
                        )

                logger.info(
                    "[crawl] Cycle %s/%s page %s: %s posts (%s new)",
                    cycle_no,
                    total_cycles,
                    page_no,
                    len(posts),
                    added_now,
                )

                if not next_cursor:
                    break
                if next_cursor in seen_cursors:
                    logger.info("[crawl] Stop: repeated cursor detected")
                    break
                if max_pages is not None and page_no >= max_pages:
                    break
                if not posts:
                    logger.info("[crawl] Stop: empty page detected")
                    break

                seen_cursors.add(next_cursor)
                cursor = next_cursor
                page_no += 1
                await asyncio.sleep(0.15)

            if max_pages is None:
                logger.info("[crawl] Cycle %s stopped at page %s (no next cursor)", cycle_no, page_no)

        if enrich_counts and all_posts:
            logger.info("[crawl] Enriching %s posts with fresh counts", len(all_posts))
            post_ids = [post["id"] for post in all_posts if post.get("id")]
            counts_map = await self.fetch_post_counts(post_ids)

            for post in all_posts:
                fresh = counts_map.get(post["id"])
                if fresh:
                    post.update(fresh)
                    if isinstance(post.get("engagement"), dict):
                        post["engagement"].update(fresh)

        logger.info("[crawl] Done. Total %s posts", len(all_posts))
        return all_posts

    def parse_posts(self, data: dict) -> list[dict]:
        root = data.get("data") or {}
        feed_data = root.get("feedData") or root.get("data", {}).get("feedData") or {}
        edges = feed_data.get("edges", [])

        if not edges and data.get("errors"):
            logger.warning("[feed] GraphQL errors: %s", self._error_messages(data))
        elif not edges and feed_data:
            logger.info("[feed] Empty edges. feedData keys=%s", list(feed_data.keys()))

        return self._parsers.parse_posts(data)

    def get_next_cursor(self, data: dict) -> Optional[str]:
        return self._parsers.get_next_cursor(data)

    @staticmethod
    def _chunks(lst: list, n: int):
        for i in range(0, len(lst), n):
            yield lst[i:i + n]

    async def close(self):
        await self._client.aclose()

    async def __aenter__(self):
        await self.init()
        return self

    async def __aexit__(self, *_):
        await self.close()
