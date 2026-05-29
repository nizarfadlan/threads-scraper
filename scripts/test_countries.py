import argparse
import asyncio

from threadsapi import ThreadsScraper
from threadsapi.exceptions import TransportError


DEFAULT_COUNTRIES = ["ID", "US", "JP", "SG", "MY", "BR", "GB", "CN", "world"]


async def run_country_checks(countries: list[str], per_page: int) -> None:
    async with ThreadsScraper(concurrent=3) as scraper:
        for country in countries:
            try:
                posts = await scraper.crawl_pages(
                    pages=1,
                    first_per_page=per_page,
                    country=country,
                    enrich_counts=False,
                    include_full_thread=False,
                )
                print(f"{country:>5} -> OK ({len(posts)} posts)")
                print(f"{country:>5} -> Sample post: {posts[0] if posts else 'N/A'}")
            except TransportError as error:
                print(f"{country:>5} -> FAIL ({error})")
            except Exception as error:
                print(f"{country:>5} -> ERROR ({type(error).__name__}: {error})")
            finally:
                print("\n" + "-" * 40 + "\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Test logged-out Threads feed availability across country codes."
    )
    parser.add_argument(
        "countries",
        nargs="*",
        default=DEFAULT_COUNTRIES,
        help='Country codes to test. Use "world" to omit specified_country.',
    )
    parser.add_argument(
        "--per-page",
        type=int,
        default=5,
        help="Number of posts requested per country test.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    asyncio.run(run_country_checks(args.countries, args.per_page))


if __name__ == "__main__":
    main()
