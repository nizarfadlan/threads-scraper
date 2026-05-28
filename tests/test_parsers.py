import unittest

from threadsapi.parsers import ThreadsParsers, parse_search_accounts


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.parsers = ThreadsParsers()

    def test_parse_search_accounts(self):
        payload = {
            "data": {
                "search_accounts": {
                    "edges": [
                        {
                            "node": {
                                "id": "u1",
                                "pk": "u1",
                                "username": "alice",
                                "full_name": "Alice",
                                "is_verified": True,
                                "text_post_app_is_private": False,
                                "profile_pic_url": "https://img.example/alice.jpg",
                                "biography": "hello",
                                "follower_count": 10,
                                "following_count": 5,
                                "text_post_app_count": 2,
                            }
                        }
                    ]
                }
            }
        }

        users = parse_search_accounts(payload)

        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["username"], "alice")
        self.assertTrue(users[0]["is_verified"])
        self.assertEqual(users[0]["profile_url"], "https://www.threads.com/@alice")

    def test_configured_base_url_is_used_for_urls(self):
        payload = {
            "data": {
                "search_accounts": {
                    "edges": [{"node": {"id": "u1", "username": "alice"}}]
                }
            }
        }
        parsers = ThreadsParsers(base_url="https://threads.example/")

        users = parsers.parse_search_accounts(payload)

        self.assertEqual(users[0]["profile_url"], "https://threads.example/@alice")
        self.assertEqual(parsers._build_permalink("ABC1"), "https://threads.example/t/ABC1")

    def test_parse_posts_and_cursor(self):
        post = {
            "pk": "p1",
            "code": "ABC1",
            "taken_at": 1700000000,
            "media_type": 0,
            "like_count": 2,
            "user": {"pk": "u1", "username": "alice", "full_name": "Alice", "is_verified": False},
            "text_post_app_info": {
                "text_fragments": {"fragments": [{"plaintext": "hello world"}]},
                "direct_reply_count": 1,
                "repost_count": 0,
                "reshare_count": 0,
                "quote_count": 0,
            },
        }
        payload = {
            "data": {
                "feedData": {
                    "edges": [
                        {
                            "text_post_app_thread": {
                                "pk": "thread1",
                                "thread_items": [{"post": post}],
                            }
                        }
                    ],
                    "page_info": {"has_next_page": True, "end_cursor": "CURSOR_1"},
                }
            }
        }

        posts = self.parsers.parse_posts(payload)
        cursor = self.parsers.get_next_cursor(payload)

        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["id"], "p1")
        self.assertEqual(posts[0]["thread"]["item_index"], 1)
        self.assertEqual(posts[0]["thread"]["item_total"], 1)
        self.assertEqual(cursor, "CURSOR_1")

    def test_parse_detail_thread_filters_same_author_and_keeps_media(self):
        root = {
            "pk": "1",
            "code": "ROOT",
            "taken_at": 1700000000,
            "media_type": 0,
            "like_count": 1,
            "user": {"pk": "u1", "username": "alice", "full_name": "Alice", "is_verified": False},
            "text_post_app_info": {
                "text_fragments": {"fragments": [{"plaintext": "part 1"}]},
                "direct_reply_count": 0,
                "repost_count": 0,
                "reshare_count": 0,
                "quote_count": 0,
            },
        }
        second_same_author = {
            "pk": "2",
            "code": "SECOND",
            "taken_at": 1700000010,
            "media_type": 2,
            "like_count": 3,
            "user": {"pk": "u1", "username": "alice", "full_name": "Alice", "is_verified": False},
            "video_versions": [{"url": "https://video.example/clip.mp4"}],
            "text_post_app_info": {
                "text_fragments": {"fragments": [{"plaintext": "part 2"}]},
                "direct_reply_count": 1,
                "repost_count": 0,
                "reshare_count": 0,
                "quote_count": 0,
            },
        }
        reply_other_author = {
            "pk": "3",
            "code": "REPLY",
            "taken_at": 1700000020,
            "media_type": 0,
            "like_count": 0,
            "user": {"pk": "u2", "username": "bob", "full_name": "Bob", "is_verified": False},
            "text_post_app_info": {
                "text_fragments": {"fragments": [{"plaintext": "reply"}]},
            },
        }

        payload = {
            "data": {
                "data": {
                    "edges": [
                        {
                            "node": {
                                "thread_items": [
                                    {"post": root},
                                    {"post": second_same_author},
                                    {"post": reply_other_author},
                                ]
                            }
                        }
                    ]
                }
            }
        }

        posts = self.parsers.parse_detail_thread_posts(payload, "1")

        self.assertEqual([post["id"] for post in posts], ["1", "2"])
        self.assertEqual(posts[1]["media"]["kind"], "video")
        self.assertIn("https://video.example/clip.mp4", posts[1]["media"]["videos"])
        self.assertEqual(posts[1]["thread"]["item_index"], 2)
        self.assertEqual(posts[1]["thread"]["item_total"], 2)


if __name__ == "__main__":
    unittest.main()
