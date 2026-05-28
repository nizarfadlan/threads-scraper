from __future__ import annotations

import asyncio
import json
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Literal, Optional
from urllib.parse import urlencode, urlparse

import httpx

from .config import RetryPolicy
from .exceptions import GraphQLDecodeError, RateLimitError, TransportError
from .registry import QueryRegistry
from .session import TokenStore

logger = logging.getLogger(__name__)

RefreshReason = Literal["auth", "doc_id", "execution_error"]


class GraphQLTransport:
    """HTTP transport for Threads GraphQL replay and token/doc_id refresh."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        registry: QueryRegistry,
        tokens: TokenStore,
        graphql_url: str,
        semaphore: asyncio.Semaphore,
        refresh_callback: Callable[[RefreshReason], Awaitable[None]],
        app_id: str | None,
        asbd_id: str | None,
        base_url: str,
        retry_policy: RetryPolicy | None = None,
    ):
        self.client = client
        self.registry = registry
        self.tokens = tokens
        self.graphql_url = graphql_url
        self.semaphore = semaphore
        self.refresh_callback = refresh_callback
        self.app_id = app_id
        self.asbd_id = asbd_id
        self.base_url = base_url.rstrip("/")
        self.retry_policy = retry_policy or RetryPolicy()

    def _is_retryable_graphql_error(self, message: str) -> bool:
        head = message.lower()
        return any(token in head for token in ["rate limit", "try again", "temporar", "please wait"])

    def _backoff_delay(self, attempt: int) -> float:
        delay = self.retry_policy.delay_for_attempt(attempt)
        if self.retry_policy.jitter_seconds > 0:
            delay += random.uniform(0.0, self.retry_policy.jitter_seconds)
        return delay

    async def _sleep_before_retry(self, attempt: int) -> None:
        await asyncio.sleep(self._backoff_delay(attempt))

    def _rate_limit_error(self, friendly_name: str, message: str) -> RateLimitError:
        return RateLimitError(f"rate limit for {friendly_name}: {message}")

    def _transport_error(self, friendly_name: str, message: str) -> TransportError:
        return TransportError(f"transport failed for {friendly_name}: {message}")

    def _decode_error(self, friendly_name: str, message: str) -> GraphQLDecodeError:
        return GraphQLDecodeError(f"decode failed for {friendly_name}: {message}")

    def _graphq_error(self, friendly_name: str, message: str) -> TransportError:
        return TransportError(f"graphql error for {friendly_name}: {message}")

    async def _refresh_tokens(self, response_status: int, friendly_name: str) -> None:
        logger.info("[gql] HTTP %s for %s; refreshing tokens", response_status, friendly_name)
        await self.refresh_callback("auth")

    @staticmethod
    def _captured_header(source: dict[str, str], name: str) -> str | None:
        value = httpx.Headers(source).get(name)
        return value if isinstance(value, str) and value else None

    def _adopt_runtime_headers(self, source: dict[str, str]) -> None:
        if self.app_id is None and (app_id := self._captured_header(source, "X-IG-App-ID")):
            self.app_id = app_id
        if self.asbd_id is None and (asbd_id := self._captured_header(source, "X-ASBD-ID")):
            self.asbd_id = asbd_id

    def _build_headers(
        self,
        friendly_name: str,
        request_headers: Optional[dict[str, str]],
    ) -> dict[str, str]:
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-FB-Friendly-Name": friendly_name,
            "X-FB-LSD": self.tokens.lsd,
        }
        if request_headers:
            headers.update(request_headers)
            headers["X-FB-Friendly-Name"] = friendly_name
            headers["X-FB-LSD"] = self.tokens.lsd
        if self.app_id:
            headers["X-IG-App-ID"] = self.app_id
        if self.asbd_id:
            headers["X-ASBD-ID"] = self.asbd_id
        return headers

    def _build_params(
        self,
        friendly_name: str,
        query_key: str,
        variables: dict,
        request_params: Optional[dict[str, str]],
    ) -> dict[str, str]:
        params = self.tokens.as_base_params()
        if request_params:
            params.update({
                key: value
                for key, value in request_params.items()
                if key not in {"fb_api_req_friendly_name", "variables", "doc_id"}
                and isinstance(value, str)
                and value
            })
        params.update({
            "fb_api_req_friendly_name": friendly_name,
            "variables": json.dumps(variables, separators=(",", ":")),
            "doc_id": self.registry.get(query_key),
        })
        return params

    async def _post(
        self,
        friendly_name: str,
        query_key: str,
        variables: dict,
        request_params: Optional[dict[str, str]],
        request_headers: Optional[dict[str, str]],
    ) -> httpx.Response:
        params = self._build_params(friendly_name, query_key, variables, request_params)
        headers = self._build_headers(friendly_name, request_headers)
        return await self.client.post(
            self.graphql_url,
            content=urlencode(params),
            headers=headers,
        )

    async def _request_with_retries(
        self,
        query_key: str,
        friendly_name: str,
        variables: dict,
        request_params: Optional[dict[str, str]],
        request_headers: Optional[dict[str, str]],
        max_retries: int,
    ) -> dict:
        last_error: Exception | None = None

        for attempt in range(max_retries + 1):
            try:
                response = await self._post(
                    friendly_name=friendly_name,
                    query_key=query_key,
                    variables=variables,
                    request_params=request_params,
                    request_headers=request_headers,
                )
            except httpx.HTTPError as error:
                last_error = self._transport_error(friendly_name, str(error))
                logger.warning("[gql] Transport error for %s: %s", friendly_name, error)
                if attempt < max_retries:
                    await self._sleep_before_retry(attempt)
                    continue
                raise last_error

            if response.status_code in (401, 403):
                await self._refresh_tokens(response.status_code, friendly_name)
                continue

            try:
                data = self.decode_gql_response(response)
            except (ValueError, json.JSONDecodeError) as error:
                content_type = response.headers.get("content-type", "unknown")
                snippet = " ".join(response.text[:180].split())
                logger.warning(
                    "[gql] Non-JSON response for %s: HTTP %s, %s, %s; body=%r",
                    friendly_name,
                    response.status_code,
                    content_type,
                    error,
                    snippet,
                )
                last_error = self._decode_error(friendly_name, str(error))
                if attempt < max_retries:
                    await self._sleep_before_retry(attempt)
                    continue
                raise last_error

            errors = self.error_messages(data)
            if not errors:
                return data

            head = errors[0]
            if self.registry.is_doc_id_error(data):
                logger.info("[gql] doc_id expired for %s, refreshing", query_key)
                await self.refresh_callback("doc_id")
                continue

            logger.warning("[gql] GraphQL error for %s: %s", friendly_name, head)

            if self._is_retryable_graphql_error(head):
                last_error = self._rate_limit_error(friendly_name, head)
                if attempt < max_retries:
                    await self._sleep_before_retry(attempt)
                    continue
                raise last_error

            if "execution error" in head.lower():
                logger.info("[gql] Execution error for %s; refreshing state", friendly_name)
                await self.refresh_callback("execution_error")
                continue

            raise self._graphq_error(friendly_name, head)

        if last_error:
            raise last_error
        raise self._transport_error(friendly_name, "request failed without response")

    def set_tokens(self, tokens: TokenStore) -> None:
        self.tokens = tokens

    def apply_runtime_tokens(self, tokens: TokenStore) -> None:
        self.set_tokens(tokens)
        self._adopt_runtime_headers(tokens.feed_seed_headers)
        self._adopt_runtime_headers(tokens.feed_pagination_headers)
        cookie_header = "; ".join(f"{key}={value}" for key, value in tokens.cookies.items())
        headers = {
            "X-FB-LSD": tokens.lsd,
            "Referer": f"{self.base_url}/",
            "Origin": self.base_url,
        }
        if self.asbd_id:
            headers["X-ASBD-ID"] = self.asbd_id
        if self.app_id:
            headers["X-IG-App-ID"] = self.app_id
        if tokens.csrf_token:
            headers["X-CSRFToken"] = tokens.csrf_token
        if cookie_header:
            headers["Cookie"] = cookie_header

        self.client.headers.update(headers)
        self.client.cookies.clear()
        if tokens.cookies:
            self.client.cookies.update(tokens.cookies)
        if tokens.csrf_token:
            hostname = (urlparse(self.base_url).hostname or "").strip()
            if hostname:
                self.client.cookies.set("csrftoken", tokens.csrf_token, domain=f".{hostname}", path="/")

    async def extract_doc_ids_from_bundles(self, js_urls: list[str]) -> None:
        logger.info("[docid] Scanning %s JS bundles", len(js_urls))

        found = 0
        scanned = 0
        for url in js_urls[:12]:
            try:
                response = await self.client.get(url)
                scanned += 1
                if response.status_code == 200:
                    updated = self.registry.update_from_js(response.text)
                    found += updated
                else:
                    logger.debug("[docid] Skip %s: HTTP %s", url, response.status_code)
            except Exception as error:
                logger.warning("[docid] Error fetching %s: %s", url, error)

        logger.info("[docid] Updated %s doc_ids from %s bundles", found, scanned)

    @staticmethod
    def error_messages(response: dict) -> list[str]:
        messages: list[str] = []
        for err in response.get("errors", []):
            if isinstance(err, dict):
                message = err.get("message")
                summary = message if isinstance(message, str) else json.dumps(err, ensure_ascii=False)
            else:
                summary = str(err)
            messages.append(summary)
        return messages

    @staticmethod
    def decode_gql_response(response: httpx.Response) -> dict:
        """Decodes GraphQL responses with optional anti-hijacking prefixes."""
        text = response.text.lstrip()
        for prefix in ("for (;;);", "while (1);"):
            if text.startswith(prefix):
                text = text[len(prefix):].lstrip()
                break
        if not text:
            raise ValueError("empty response body")
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("unexpected GraphQL response shape")
        return data

    async def gql_request(
        self,
        query_key: str,
        friendly_name: str,
        variables: dict,
        retry: int | None = None,
        request_params: Optional[dict[str, str]] = None,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict:
        max_retries = self.retry_policy.max_retries if retry is None else retry
        async with self.semaphore:
            return await self._request_with_retries(
                query_key=query_key,
                friendly_name=friendly_name,
                variables=variables,
                request_params=request_params,
                request_headers=request_headers,
                max_retries=max_retries,
            )
