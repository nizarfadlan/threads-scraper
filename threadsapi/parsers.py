from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


class ThreadsParsers:
    def __init__(self, base_url: str = "https://www.threads.com"):
        self.base_url = base_url.rstrip("/")

    def build_profile_url(self, username: Optional[str]) -> Optional[str]:
        if not username:
            return None
        return f"{self.base_url}/@{username}"

    @staticmethod
    def _post_author_key(post: dict) -> Optional[str]:
        user = post.get("user") if isinstance(post, dict) else None
        if not isinstance(user, dict):
            return None
        for key in ("pk", "id", "username"):
            value = user.get(key)
            if value:
                return str(value)
        return None

    @staticmethod
    def _detail_edges(data: dict) -> list[dict]:
        root = data.get("data") if isinstance(data, dict) else {}
        inner = root.get("data") if isinstance(root, dict) else {}
        edges = inner.get("edges") if isinstance(inner, dict) else []
        return edges if isinstance(edges, list) else []

    def parse_search_accounts(self, data: dict) -> list[dict]:
        """Parse Threads account search results into compact profile documents."""
        root = data.get("data") or {}
        edges = (
            (root.get("search_accounts") or {}).get("edges")
            or (root.get("users") or {}).get("edges")
            or ((root.get("data") or {}).get("search_accounts") or {}).get("edges")
            or []
        )

        users = []
        for edge in edges:
            node = edge.get("node", {})
            if not node:
                continue

            friendship = node.get("friendship_status") or {}
            fediverse = node.get("text_post_app_fediverse_profile_info") or {}
            users.append({
                "id": node.get("id") or node.get("pk"),
                "pk": node.get("pk"),
                "username": node.get("username"),
                "full_name": node.get("full_name"),
                "is_verified": node.get("is_verified", False),
                "is_private": node.get("text_post_app_is_private", False),
                "profile_pic_url": node.get("profile_pic_url"),
                "bio": node.get("biography") or node.get("bio"),
                "follower_count": node.get("follower_count"),
                "following_count": node.get("following_count"),
                "thread_count": node.get("text_post_app_count"),
                "is_federated": fediverse.get("is_federated", False),
                "is_following": friendship.get("following"),
                "is_followed_by": friendship.get("followed_by"),
                "is_muting": friendship.get("muting"),
                "profile_url": self.build_profile_url(node.get("username")),
            })

        return users

    def parse_detail_thread_posts(self, data: dict, root_post_id: str) -> list[dict]:
        raw_parts: list[dict] = []
        root_author_key: Optional[str] = None

        for edge in self._detail_edges(data):
            node = edge.get("node") if isinstance(edge, dict) else None
            if not isinstance(node, dict):
                continue
            for item in node.get("thread_items") or []:
                post = item.get("post") if isinstance(item, dict) else None
                if not isinstance(post, dict) or not post.get("pk"):
                    continue
                raw_parts.append(post)
                if str(post.get("pk")) == str(root_post_id):
                    root_author_key = self._post_author_key(post)

        if not raw_parts or not root_author_key:
            return []

        same_author_parts = [
            post for post in raw_parts
            if self._post_author_key(post) == root_author_key
        ]
        if not any(str(post.get("pk")) == str(root_post_id) for post in same_author_parts):
            return []

        item_total = len(same_author_parts)
        parsed_posts: list[dict] = []
        for idx, post in enumerate(same_author_parts, start=1):
            parsed = self._parse_single_post(
                post,
                item_index=idx,
                item_total=item_total,
                thread_pk=root_post_id,
            )
            if parsed:
                parsed_posts.append(parsed)
        return parsed_posts

    def parse_posts(self, data: dict) -> list[dict]:
        root = data.get("data") or {}
        feed_data = root.get("feedData") or root.get("data", {}).get("feedData") or {}
        edges = feed_data.get("edges", [])

        posts = []
        for edge in edges:
            thread = (
                edge.get("text_post_app_thread")
                or edge.get("node", {}).get("text_post_app_thread", {})
            )
            thread_items = thread.get("thread_items", []) or []
            total_items = len(thread_items)
            thread_pk = thread.get("pk") or thread.get("id")

            for idx, item in enumerate(thread_items):
                post = item.get("post", {})
                if not post:
                    continue
                parsed = self._parse_single_post(
                    post,
                    item_index=idx + 1,
                    item_total=total_items,
                    thread_pk=thread_pk,
                )
                if parsed:
                    posts.append(parsed)

        return posts

    @staticmethod
    def _pick_best_candidate(candidates: list[dict]) -> Optional[str]:
        if not candidates:
            return None
        best = max(candidates, key=lambda x: x.get("height", 0) * x.get("width", 0))
        return best.get("url")

    @staticmethod
    def _append_unique_url(target: list[str], url: Any) -> None:
        if isinstance(url, str) and url and url not in target:
            target.append(url)

    def _collect_media_nodes(self, post: dict) -> list[dict]:
        info = post.get("text_post_app_info", {})
        share_info = info.get("share_info", {})
        linked_inline_media = info.get("linked_inline_media") or []

        nodes: list[dict] = [post]
        nodes.extend(media for media in (post.get("carousel_media") or []) if isinstance(media, dict))
        nodes.extend(media for media in linked_inline_media if isinstance(media, dict))

        quoted_post = share_info.get("quoted_post")
        if isinstance(quoted_post, dict):
            nodes.append(quoted_post)
            nodes.extend(media for media in (quoted_post.get("carousel_media") or []) if isinstance(media, dict))

        link_preview_info = info.get("link_preview_attachment") or {}
        if isinstance(link_preview_info, dict):
            nodes.append(link_preview_info)

        link_preview_share = share_info.get("link_preview_attachment") or {}
        if isinstance(link_preview_share, dict):
            nodes.append(link_preview_share)

        return nodes

    def _collect_image_candidate_urls(self, node: dict) -> list[str]:
        urls: list[str] = []
        image_versions = node.get("image_versions2") or {}

        candidate_lists: list[Any] = []
        for key in ("candidates", "additional_candidates", "versions"):
            values = image_versions.get(key)
            if isinstance(values, list):
                candidate_lists.append(values)

        for candidates in candidate_lists:
            best = self._pick_best_candidate(candidates)
            self._append_unique_url(urls, best)
            for candidate in candidates:
                if isinstance(candidate, dict):
                    self._append_unique_url(urls, candidate.get("url"))

        return urls

    def _extract_image_urls(self, post: dict) -> list[str]:
        images: list[str] = []
        media_nodes = self._collect_media_nodes(post)
        for node in media_nodes:
            for candidate_url in self._collect_image_candidate_urls(node):
                self._append_unique_url(images, candidate_url)

            self._append_unique_url(images, node.get("image_url"))
            self._append_unique_url(images, node.get("display_url"))
            self._append_unique_url(images, node.get("thumbnail_url"))
            self._append_unique_url(images, node.get("preview_image_url"))

        return images

    def _extract_video_info(self, post: dict) -> dict[str, Any]:
        video_urls: list[str] = []
        thumbnail_urls: list[str] = []
        media_nodes = self._collect_media_nodes(post)

        for media in media_nodes:
            video_versions = media.get("video_versions") or []
            for version in video_versions:
                self._append_unique_url(video_urls, version.get("url"))

            for candidate_url in self._collect_image_candidate_urls(media):
                self._append_unique_url(thumbnail_urls, candidate_url)

            self._append_unique_url(thumbnail_urls, media.get("image_url"))
            self._append_unique_url(thumbnail_urls, media.get("display_url"))
            self._append_unique_url(thumbnail_urls, media.get("thumbnail_url"))
            self._append_unique_url(thumbnail_urls, media.get("preview_image_url"))

        if not video_urls:
            clips = (
                post.get("clips_metadata", {})
                .get("original_sound_info", {})
                .get("progressive_download_url")
            )
            self._append_unique_url(video_urls, clips)

        duration = (
            post.get("video_duration")
            or post.get("video_duration_ms")
            or post.get("video_duration_in_ms")
        )

        return {
            "video_urls": video_urls,
            "thumbnail_urls": thumbnail_urls,
            "has_video": bool(video_urls),
            "video_duration": duration,
        }

    def _build_permalink(self, code: Optional[str]) -> Optional[str]:
        if not code:
            return None
        return f"{self.base_url}/t/{code}"

    @staticmethod
    def _detect_primary_media_kind(images: list[str], video_urls: list[str]) -> str:
        if video_urls:
            return "video"
        if images:
            return "image"
        return "text"

    @staticmethod
    def _to_iso_datetime(timestamp: Any) -> Optional[str]:
        if timestamp in (None, ""):
            return None
        try:
            return datetime.fromtimestamp(int(timestamp), tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OSError):
            return None

    def _build_index_document(
        self,
        post: dict,
        user: dict,
        info: dict,
        text: str,
        images: list[str],
        video_info: dict[str, Any],
        quoted: Optional[dict],
        item_index: int,
        item_total: int,
        thread_pk: Optional[str],
    ) -> dict[str, Any]:
        post_id = post.get("pk")
        code = post.get("code")
        url = self._build_permalink(code)
        thread_item_label = f"{item_index}/{item_total}" if item_total > 1 else None
        thread_item_key = f"{thread_pk or post_id}:{item_index}/{item_total}"
        timestamp = post.get("taken_at")
        taken_at_iso = self._to_iso_datetime(timestamp)
        video_urls = video_info["video_urls"]
        primary_media_kind = self._detect_primary_media_kind(images, video_urls)

        media = {
            "kind": primary_media_kind,
            "type_code": post.get("media_type"),
            "has_image": bool(images),
            "has_video": video_info["has_video"],
            "image_urls": images,
            "video_urls": video_urls,
            "thumbnail_urls": video_info["thumbnail_urls"],
            "video_duration": video_info["video_duration"],
            "primary_image_url": images[0] if images else None,
            "primary_video_url": video_urls[0] if video_urls else None,
        }

        thread_part = {
            "thread_id": thread_pk,
            "item_index": item_index,
            "item_total": item_total,
            "item_label": thread_item_label,
            "item_key": thread_item_key,
            "is_multi_item": item_total > 1,
        }

        engagement = {
            "like_count": post.get("like_count") or 0,
            "reply_count": info.get("direct_reply_count") or 0,
            "repost_count": info.get("repost_count") or 0,
            "reshare_count": info.get("reshare_count") or 0,
            "quote_count": info.get("quote_count") or 0,
        }

        author = {
            "id": user.get("pk") or user.get("id"),
            "username": user.get("username"),
            "full_name": user.get("full_name"),
            "is_verified": user.get("is_verified", False),
            "profile_pic_url": user.get("profile_pic_url"),
        }

        return {
            "id": post_id,
            "post_id": post_id,
            "thread_item_key": thread_item_key,
            "code": code,
            "url": url,
            "text": text,
            "content_text": text,
            "media_type": post.get("media_type"),
            "primary_media_kind": primary_media_kind,
            "taken_at": timestamp,
            "taken_at_iso": taken_at_iso,
            "author": author,
            "username": author["username"],
            "full_name": author["full_name"],
            "is_verified": author["is_verified"],
            "engagement": engagement,
            "like_count": engagement["like_count"],
            "reply_count": engagement["reply_count"],
            "repost_count": engagement["repost_count"],
            "reshare_count": engagement["reshare_count"],
            "quote_count": engagement["quote_count"],
            "images": images,
            "video_urls": video_urls,
            "has_video": video_info["has_video"],
            "video_duration": video_info["video_duration"],
            "quoted": quoted,
            "media": media,
            "thread_id": thread_pk,
            "thread_item_index": item_index,
            "thread_item_total": item_total,
            "thread_item_label": thread_item_label,
            "thread_part": thread_part,
            "indexing": {
                "document_type": "threads_post",
                "routing_key": thread_pk or post_id,
                "content_hash_basis": f"{post_id}:{timestamp}:{item_index}/{item_total}",
            },
        }

    def _parse_single_post(
        self,
        post: dict,
        item_index: int = 1,
        item_total: int = 1,
        thread_pk: Optional[str] = None,
    ) -> Optional[dict]:
        info = post.get("text_post_app_info", {})
        user = post.get("user", {})

        text = "".join(
            fragment.get("plaintext", "")
            for fragment in info.get("text_fragments", {}).get("fragments", [])
        )

        images = self._extract_image_urls(post)
        video_info = self._extract_video_info(post)

        quoted = None
        quoted_post = info.get("share_info", {}).get("quoted_post")
        if quoted_post:
            quoted_text = "".join(
                fragment.get("plaintext", "")
                for fragment in quoted_post.get("text_post_app_info", {})
                .get("text_fragments", {})
                .get("fragments", [])
            )
            quoted = {
                "text": quoted_text,
                "username": quoted_post.get("user", {}).get("username"),
                "like_count": quoted_post.get("like_count"),
            }

        return self._build_index_document(
            post=post,
            user=user,
            info=info,
            text=text,
            images=images,
            video_info=video_info,
            quoted=quoted,
            item_index=item_index,
            item_total=item_total,
            thread_pk=thread_pk,
        )

    @staticmethod
    def get_next_cursor(data: dict) -> Optional[str]:
        root = data.get("data") or {}
        feed_data = root.get("feedData") or root.get("data", {}).get("feedData") or {}
        page_info = feed_data.get("page_info", {})
        if page_info.get("has_next_page"):
            return page_info.get("end_cursor")
        return None


def parse_search_accounts(data: dict, base_url: str = "https://www.threads.com") -> list[dict]:
    return ThreadsParsers(base_url=base_url).parse_search_accounts(data)
