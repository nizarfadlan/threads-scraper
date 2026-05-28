# ThreadsAPI

ThreadsAPI is a reusable Python library for collecting public Threads feed data using GraphQL replay.
It is designed for maintainability, explicit configuration, and production-oriented error handling.

> **Disclaimer**
> This project is provided **only for educational, research, or entertainment purposes**.
> Users are responsible for complying with applicable laws, platform terms of service, and data privacy requirements.

## Key Capabilities

- Fetch public logged-out Threads feed data with multi-page pagination.
- Capture runtime replay parameters (tokens, cookies, request metadata).
- Refresh GraphQL `doc_id` values from JavaScript bundles.
- Expand same-author thread continuations, including media in child posts.
- Export OpenSearch-friendly post documents.
- Optionally persist local session state to JSON.

## Installation

This project uses `uv` and `pyproject.toml` as the dependency source of truth.

```bash
uv sync
uv run scrapling install
```

If browser assets need to be reinstalled:

```bash
uv run scrapling install --force
```

## Quick Start

```python
from threadsapi import ThreadsScraper

async with ThreadsScraper(concurrent=3) as scraper:
    posts = await scraper.crawl_pages(
        pages=3,
        country="ID",
        include_full_thread=True,
    )
```

## Configuration

### Using `ScraperConfig`

```python
from threadsapi import ScraperConfig, ThreadsScraper

config = ScraperConfig(
    concurrent=3,
    mode="anonymous",
    bootstrap_strategy="auto",
)

async with ThreadsScraper(config=config) as scraper:
    posts = await scraper.crawl_pages(pages=2)
```

### From environment variables

Copy the example configuration and export or load it into your runtime environment:

```bash
cp .env.example .env
```

```python
from threadsapi import ScraperConfig

config = ScraperConfig.from_env()
```

See [`.env.example`](.env.example) for all supported environment variable names and default example values. `ScraperConfig.from_env()` reads variables already available in the process environment; load `.env` through your application runner or environment management tool when needed.

### From YAML

Copy the example file before customizing local values:

```bash
cp threadsapi.example.yaml threadsapi.yaml
```

```python
from threadsapi import ScraperConfig

config = ScraperConfig.from_yaml("threadsapi.yaml")
```

See [`threadsapi.example.yaml`](threadsapi.example.yaml) for a complete configuration example.

### `ThreadsScraper` constructor options

```python
ThreadsScraper(
    concurrent=3,
    mode="anonymous",                 # "anonymous" | "authenticated"
    bootstrap_strategy="auto",        # "auto" | "http" | "browser"
    session_path="threads-session.json",
    persist_session=False,
    base_url="https://www.threads.com",
    graphql_url="https://www.threads.com/graphql/query",
    app_id=None,
    asbd_id=None,
    user_agent="...",
    timeout_seconds=30,
)
```

`app_id` and `asbd_id` are public runtime header values observed from Threads web requests. They are optional: when omitted, the scraper can adopt them from captured runtime request headers during bootstrap. GraphQL document IDs are also public runtime values and may change over time.

## Bootstrap Strategies

- `auto` (default): try lightweight HTTP bootstrap, then fallback to browser bootstrap when replay state is incomplete.
- `http`: use HTTP bootstrap only (lighter, but can miss pagination templates).
- `browser`: always bootstrap through browser capture (more stable for pagination capture).

## Authenticated Mode and Session Persistence

- This library does **not** automate username/password login.
- Authenticated mode expects a pre-existing local session/token JSON file.
- When `persist_session=True`, refreshed runtime state is saved back to `session_path`.

Example:

```python
async with ThreadsScraper(
    mode="authenticated",
    bootstrap_strategy="auto",
    session_path="threads-session.json",
    persist_session=True,
) as scraper:
    posts = await scraper.crawl_pages(pages=2, include_full_thread=True)
```

## Error Model

ThreadsAPI uses typed exceptions for explicit handling:

- `ConfigError`: invalid runtime configuration
- `BootstrapError`: failed HTTP/browser bootstrap
- `TransportError`: terminal GraphQL transport failure
- `GraphQLDecodeError`: non-JSON or invalid GraphQL response body
- `RateLimitError`: retry budget exhausted for retryable rate-limit responses

## Security Notes

Session JSON files may contain sensitive cookies/tokens:

- Do not commit session files to Git.
- Keep them in a secure local/private environment.
- Do not share token/cookie values in logs, issues, or public channels.

## Development

Run example:

```bash
uv run python example.py
```

Run tests:

```bash
uv run python -m unittest discover -s tests -p "test_*.py"
uv run python -m py_compile threadsapi/*.py tests/test_*.py example.py scripts/test_countries.py
```

Test country availability quickly:

```bash
uv run python scripts/test_countries.py
uv run python scripts/test_countries.py ID US JP world --per-page 3
```

## Project Structure

```text
threadsapi/
├── __init__.py      # public exports
├── client.py        # ThreadsScraper orchestration
├── session.py       # token/session model + JSON persistence
├── registry.py      # doc_id registry/discovery
├── bootstrap.py     # HTTP/browser/session bootstrap
├── transport.py     # GraphQL request lifecycle and retry handling
└── parsers.py       # parsing and OpenSearch document mapping
```

## Troubleshooting

| Issue | Resolution |
|---|---|
| `ModuleNotFoundError: No module named 'curl_cffi'` | Ensure `scrapling[fetchers]` is installed, then run `uv sync` |
| Missing browser executable | Run `uv run scrapling install` |
| Deprecated `Use StealthyFetcher.configure()` warning | Use `StealthyFetcher.configure(...)` and `StealthyFetcher.async_fetch(...)` |
