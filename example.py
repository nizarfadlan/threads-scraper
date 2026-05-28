"""Minimal runnable example for collecting public Threads feed data.

Run with:
    uv run python example.py
"""

import asyncio
import json
from pathlib import Path

from threadsapi import ThreadsScraper

OUTPUT_PATH = Path("output.json")


async def main() -> None:
    """Collect a small public feed sample and store it as JSON."""
    async with ThreadsScraper(concurrent=3) as scraper:
        posts = await scraper.crawl_pages(
            pages=3,
            country="ID",
            enrich_counts=False,
            include_full_thread=True,
        )

    output = {
        "country": "ID",
        "total": len(posts),
        "posts": posts,
    }
    OUTPUT_PATH.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(posts)} posts to {OUTPUT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())
