import asyncio
import unittest
from unittest.mock import AsyncMock

import httpx

from threadsapi.config import RetryPolicy
from threadsapi.exceptions import GraphQLDecodeError, RateLimitError, TransportError
from threadsapi.registry import QueryRegistry
from threadsapi.session import TokenStore
from threadsapi.transport import GraphQLTransport


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient()
        self.registry = QueryRegistry()
        self.tokens = TokenStore(lsd="abc", rev="1", hsi="2")
        self.refresh_callback = AsyncMock()
        self.transport = GraphQLTransport(
            client=self.client,
            registry=self.registry,
            tokens=self.tokens,
            graphql_url="https://threads.example/graphql/query",
            semaphore=asyncio.Semaphore(1),
            refresh_callback=self.refresh_callback,
            app_id="app",
            asbd_id="asbd",
            base_url="https://threads.example",
            retry_policy=RetryPolicy(max_retries=1, base_backoff_seconds=0.001, max_backoff_seconds=0.001),
        )

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_decode_failure_raises_typed_error(self):
        response = httpx.Response(200, text="not-json", headers={"content-type": "text/plain"})
        self.transport.client.post = AsyncMock(return_value=response)

        with self.assertRaises(GraphQLDecodeError):
            await self.transport.gql_request("feed_logged_out", "TestQuery", {"x": 1})

    async def test_retry_exhaustion_raises_rate_limit_error(self):
        payload = {"errors": [{"message": "Please wait a few minutes before you try again."}]}
        response = httpx.Response(200, json=payload)
        self.transport.client.post = AsyncMock(return_value=response)

        with self.assertRaises(RateLimitError):
            await self.transport.gql_request("feed_logged_out", "TestQuery", {"x": 1})

    async def test_retryable_failure_then_success(self):
        first = httpx.Response(200, json={"errors": [{"message": "temporary issue, try again"}]})
        second = httpx.Response(200, json={"data": {"ok": True}})
        self.transport.client.post = AsyncMock(side_effect=[first, second])

        data = await self.transport.gql_request("feed_logged_out", "TestQuery", {"x": 1})

        self.assertEqual(data, {"data": {"ok": True}})
        self.assertEqual(self.transport.client.post.await_count, 2)

    async def test_doc_id_refresh_callback_is_used(self):
        expired = httpx.Response(200, json={"errors": [{"message": "invalid", "summary": "legacy query"}]})
        ok = httpx.Response(200, json={"data": {"ok": True}})
        self.transport.client.post = AsyncMock(side_effect=[expired, ok])

        data = await self.transport.gql_request("feed_logged_out", "TestQuery", {"x": 1})

        self.assertEqual(data, {"data": {"ok": True}})
        self.refresh_callback.assert_awaited_once()

    async def test_transport_http_error_raises_transport_error(self):
        request = httpx.Request("POST", "https://threads.example/graphql/query")
        self.transport.client.post = AsyncMock(side_effect=httpx.ReadTimeout("timed out", request=request))

        with self.assertRaises(TransportError):
            await self.transport.gql_request("feed_logged_out", "TestQuery", {"x": 1})


if __name__ == "__main__":
    unittest.main()
