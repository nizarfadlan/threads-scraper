import json
import tempfile
import unittest
from pathlib import Path

from threadsapi.registry import QueryRegistry
from threadsapi.session import JsonSessionStore, TokenStore


class SessionRegistryTests(unittest.TestCase):
    def test_token_store_roundtrip_preserves_replay_state(self):
        tokens = TokenStore(
            fb_dtsg="fb-token",
            lsd="abc",
            av="0",
            cookies={"csrftoken": "csrf"},
            dynamic_params={"__dyn": "dyn", "dpr": "2"},
            feed_pagination_variables={"after": "cursor", "first": 10, "data": {"reason": "pagination"}},
            feed_pagination_params={"__req": "2"},
            fetched_at=123.0,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            store = JsonSessionStore(Path(temp_dir) / "threads-session.json")
            store.save(tokens)
            loaded = store.load()

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.lsd, "abc")
        self.assertEqual(loaded.cookies["csrftoken"], "csrf")
        self.assertEqual(loaded.feed_pagination_variables["data"]["reason"], "pagination")
        self.assertEqual(loaded.as_base_params()["jazoest"], "2294")

    def test_query_registry_updates_doc_id_from_bundle_shape(self):
        registry = QueryRegistry()
        js_text = 'params:{id:"99999999999999999",metadata:{},name:"BarcelonaPostPageDirectQuery"}'

        updated = registry.update_from_js(js_text)

        self.assertEqual(updated, 1)
        self.assertEqual(registry.get("post_detail"), "99999999999999999")

    def test_session_json_is_plain_object(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "session.json"
            path.write_text(json.dumps({"lsd": "abc", "unknown": "ignored"}), encoding="utf-8")

            loaded = JsonSessionStore(path).load()

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.lsd, "abc")
        self.assertFalse(hasattr(loaded, "unknown"))


if __name__ == "__main__":
    unittest.main()
