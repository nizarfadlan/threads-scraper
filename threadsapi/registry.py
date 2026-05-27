from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class QueryRegistry:
    """Stores known query doc_ids and refreshes them from JS bundles."""

    _ids: dict[str, str] = field(default_factory=lambda: {
        "feed": "26928411296825267",
        "feed_logged_out": "35657176927260317",
        "post_counts": "26682432171439445",
        "search_accounts": "27029848310016798",
        "post_detail": "36241347595463564",
        "search_posts": "",
    })

    _name_map: dict[str, str] = field(default_factory=lambda: {
        "BarcelonaFeedPaginationDirectQuery": "feed",
        "BarcelonaLoggedOutFeedPaginationQuery": "feed_logged_out",
        "useBarcelonaBatchedDynamicPostCountsSubscriptionQuery": "post_counts",
        "useBarcelonaAccountSearchGraphQLDataSourceQuery": "search_accounts",
        "BarcelonaPostPageDirectQuery": "post_detail",
    })

    def get(self, key: str) -> str:
        return self._ids.get(key, "")

    def update_from_js(self, js_text: str) -> int:
        updated = 0
        for friendly_name, key in self._name_map.items():
            name = re.escape(friendly_name)
            patterns = [
                rf'id:"(\d{{15,}})".{{0,800}}?name:"{name}"',
                rf'"id":"(\d{{15,}})".{{0,800}}?"name":"{name}"',
                rf'name:"{name}".{{0,800}}?id:"(\d{{15,}})"',
                rf'"name":"{name}".{{0,800}}?"id":"(\d{{15,}})"',
                rf'"{name}[^"]*","(\d{{15,}})"',
            ]
            match = next(
                (found for pattern in patterns if (found := re.search(pattern, js_text, re.DOTALL))),
                None,
            )
            if not match:
                continue
            new_id = match.group(1)
            if self._ids.get(key) != new_id:
                logger.info("[registry] %s: %s -> %s", key, self._ids.get(key), new_id)
                self._ids[key] = new_id
                updated += 1

        return updated

    @staticmethod
    def is_doc_id_error(response: dict) -> bool:
        errors = response.get("errors", [])
        for err in errors:
            if not isinstance(err, dict):
                continue
            message = str(err.get("message", "")).lower()
            summary = str(err.get("summary", "")).lower()
            code = str(err.get("code", "")).lower()
            if (
                "doc_id" in message
                or "query document id" in message
                or "legacy query" in summary
                or code == "1675005"
            ):
                return True
        return False

    def to_json(self) -> str:
        return json.dumps(self._ids, indent=2)
