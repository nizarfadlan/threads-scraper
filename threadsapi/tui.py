from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import ClassVar, Optional

from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.reactive import reactive
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    Label,
    ListItem,
    ListView,
    ProgressBar,
    RichLog,
    Select,
    Static,
    Switch,
)
from textual.widget import Widget

from .client import ThreadsScraper
from .exceptions import TransportError

# ── Constants ──────────────────────────────────────────────────────────────

POPULAR_COUNTRIES = [
    ("Indonesia (ID)", "ID"),
    ("United States (US)", "US"),
    ("Japan (JP)", "JP"),
    ("Brazil (BR)", "BR"),
    ("United Kingdom (GB)", "GB"),
    ("Singapore (SG)", "SG"),
    ("Malaysia (MY)", "MY"),
    ("China (CN)", "CN"),
    ("World (no filter)", "world"),
]

DEFAULT_COUNTRY_LIST = "ID,US,JP,SG,MY,BR,GB,CN,world"

STRATEGY_OPTIONS = [
    ("Auto (HTTP → Browser)", "auto"),
    ("HTTP only", "http"),
    ("Browser only", "browser"),
]


# ── Helper Widget: Loading Overlay ────────────────────────────────────────

class StatusBar(Static):
    """Persistent status bar at the bottom."""
    message: reactive[str] = reactive("Ready", layout=True)

    def render(self) -> str:
        return f"  {self.message}"


# ── Screen: Feed Browser ──────────────────────────────────────────────────

class FeedBrowser(Widget):
    """Browse Threads feed by country with pagination."""

    def compose(self) -> ComposeResult:
        with Vertical(id="feed-controls"):
            with Horizontal(id="feed-row1"):
                yield Label("Country: ")
                yield Select[str](
                    [(label, code) for label, code in POPULAR_COUNTRIES],
                    value="ID",
                    id="feed-country",
                )
                yield Label("  Per page: ")
                yield Input(value="5", placeholder="5", id="feed-per-page", type="integer")
                yield Label("  Pages: ")
                yield Input(value="1", placeholder="1", id="feed-pages", type="integer")
            with Horizontal(id="feed-row2"):
                yield Label("Enrich counts: ")
                yield Switch(value=True, id="feed-enrich")
                yield Label("  Include full thread: ")
                yield Switch(value=False, id="feed-full-thread")
                yield Button("Fetch Feed", variant="primary", id="feed-fetch")
        with Vertical(id="feed-results"):
            yield DataTable(id="feed-table")
        yield StatusBar(id="feed-status")

    def on_mount(self) -> None:
        table = self.query_one("#feed-table", DataTable)
        table.cursor_type = "row"
        table.add_columns("id", "code", "author", "text", "likes", "replies", "taken_at")


class FeedBrowserScreen(Widget):
    """Wrapper: feed browser is the default view."""

    def compose(self) -> ComposeResult:
        yield FeedBrowser()


# ── Screen: Post Detail ───────────────────────────────────────────────────

class PostDetail(Widget):
    """View a single post by code or URL."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="detail-controls"):
            yield Label("Post ID or feed code: ")
            yield Input(placeholder="Copy id/code from Feed Browser", id="detail-input")
            yield Button("Fetch Post", variant="primary", id="detail-fetch")
        yield VerticalScroll(id="detail-content")
        yield StatusBar(id="detail-status")

    def on_mount(self) -> None:
        pass


class PostDetailScreen(Widget):
    def compose(self) -> ComposeResult:
        yield PostDetail()


# ── Screen: Thread Explorer ───────────────────────────────────────────────

class ThreadExplorer(Widget):
    """Expand a post into its full thread."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="thread-controls"):
            yield Label("Post ID or feed code: ")
            yield Input(placeholder="Copy id/code from Feed Browser", id="thread-input")
            yield Button("Expand Thread", variant="primary", id="thread-expand")
        with Vertical(id="thread-results"):
            yield DataTable(id="thread-table")
        yield StatusBar(id="thread-status")

    def on_mount(self) -> None:
        table = self.query_one("#thread-table", DataTable)
        table.cursor_type = "row"
        table.add_columns("#", "code", "author", "text", "likes", "replies")


class ThreadExplorerScreen(Widget):
    def compose(self) -> ComposeResult:
        yield ThreadExplorer()


# ── Screen: Country Checker ────────────────────────────────────────────────

class CountryChecker(Widget):
    """Run feed checks across multiple countries."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="country-checker-controls"):
            yield Label("Countries: ")
            yield Input(value=DEFAULT_COUNTRY_LIST, id="country-list-input")
            yield Label("  Per country: ")
            yield Input(value="3", placeholder="3", id="country-per-page", type="integer")
            yield Button("Run Check", variant="primary", id="country-check-run")
        yield ProgressBar(total=100, show_eta=False, id="country-progress")
        with Vertical(id="country-results"):
            yield DataTable(id="country-table")
        yield StatusBar(id="country-status")

    def on_mount(self) -> None:
        table = self.query_one("#country-table", DataTable)
        table.cursor_type = "row"
        table.add_columns("Country", "Status", "Posts", "Sample")
        self.query_one("#country-progress", ProgressBar).display = False


class CountryCheckerScreen(Widget):
    def compose(self) -> ComposeResult:
        yield CountryChecker()


# ── Screen: Engagement Stats ──────────────────────────────────────────────

class EngagementStats(Widget):
    """Fetch engagement stats for specific posts."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="stats-controls"):
            yield Label("Post IDs/codes (comma separated): ")
            yield Input(placeholder="Copy ids/codes from Feed Browser", id="stats-input")
            yield Button("Fetch Stats", variant="primary", id="stats-fetch")
        with Vertical(id="stats-results"):
            yield DataTable(id="stats-table")
        yield StatusBar(id="stats-status")

    def on_mount(self) -> None:
        table = self.query_one("#stats-table", DataTable)
        table.cursor_type = "row"
        table.add_columns("id", "code", "likes", "replies", "reposts", "reshares", "quotes")


class EngagementStatsScreen(Widget):
    def compose(self) -> ComposeResult:
        yield EngagementStats()


# ── Screen: Config & Info ─────────────────────────────────────────────────

class ConfigInfo(Widget):
    """Session configuration and bootstrap info."""

    def compose(self) -> ComposeResult:
        yield Label("Session & Config", classes="section-title")
        yield Static("", id="config-info")
        with Horizontal(id="config-buttons"):
            yield Button("Refresh Bootstrap", variant="primary", id="config-refresh")
            yield Button("Export Config", id="config-export")
            yield Button("Export Log", id="config-export-log")
            yield Button("Clear Log", variant="warning", id="config-clear")
        yield Label("", id="config-last-refresh")
        yield Label("Log Output", classes="section-title")
        yield RichLog(id="config-log", max_lines=100, wrap=True)
        yield StatusBar(id="config-status")

    def on_mount(self) -> None:
        self.query_one("#config-log", RichLog).write("Session log...")


class ConfigInfoScreen(Widget):
    def compose(self) -> ComposeResult:
        yield ConfigInfo()


# ═══════════════════════════════════════════════════════════════════════════
# MAIN APP
# ═══════════════════════════════════════════════════════════════════════════

class ThreadsTUI(App):
    """ThreadsAPI Terminal User Interface."""

    CSS = """
    Screen {
        layout: vertical;
    }
    #main {
        width: 100%;
        height: 1fr;
    }
    #sidebar {
        width: 24;
        height: 1fr;
        border: solid $primary;
        background: $surface;
    }
    #sidebar ListView {
        height: 1fr;
    }
    #sidebar ListView > ListItem {
        padding: 1 2;
    }
    #sidebar ListView > ListItem.--highlight {
        background: $accent;
        color: $text;
    }
    #content {
        width: 1fr;
        height: 1fr;
        padding: 1 2;
    }
    FeedBrowser,
    PostDetail,
    ThreadExplorer,
    CountryChecker,
    EngagementStats,
    ConfigInfo {
        width: 100%;
        height: 1fr;
    }

    /* Shared control row styles */
    Horizontal {
        height: 3;
        margin-bottom: 1;
    }
    Horizontal Label {
        padding: 0 1;
        content-align: center middle;
    }
    Input {
        width: 20;
    }
    #feed-country {
        width: 24;
    }
    #country-list-input {
        width: 40;
    }
    #detail-input, #thread-input, #stats-input {
        width: 50;
    }

    /* DataTables */
    DataTable {
        height: 1fr;
        margin-top: 1;
        border: solid $surface-darken-1;
    }
    DataTable > .datatable--header {
        background: $surface-darken-1;
        text-style: bold;
    }

    /* Scroll area for post detail */
    VerticalScroll {
        height: 1fr;
        margin-top: 1;
        border: solid $surface-darken-1;
        padding: 1 2;
    }

    /* Progress bar */
    ProgressBar {
        height: 1;
        margin-top: 1;
    }
    ProgressBar Bar {
        background: $accent;
    }

    /* Section titles */
    .section-title {
        text-style: bold underline;
        margin-top: 1;
        margin-bottom: 1;
    }

    /* Status bar */
    StatusBar {
        height: 1;
        dock: bottom;
        background: $surface-darken-2;
        color: $text-muted;
        text-style: italic;
    }

    /* Log panel */
    RichLog {
        height: 1fr;
        margin-top: 1;
        border: solid $surface-darken-1;
    }

    /* Buttons */
    Button {
        margin-left: 1;
    }
    #config-buttons {
        height: 3;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=10),
        Binding("f1", "nav('feed')", "Feed", priority=10),
        Binding("f2", "nav('post')", "Post Detail", priority=10),
        Binding("f3", "nav('thread')", "Thread", priority=10),
        Binding("f4", "nav('country')", "Countries", priority=10),
        Binding("f5", "nav('stats')", "Stats", priority=10),
        Binding("f6", "nav('config')", "Config", priority=10),
    ]

    NAV_ITEMS: ClassVar[list[tuple[str, str]]] = [
        ("Feed Browser", "feed"),
        ("Post Detail", "post"),
        ("Thread Explorer", "thread"),
        ("Country Checker", "country"),
        ("Engagement Stats", "stats"),
        ("Config & Info", "config"),
    ]

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._scraper: Optional[ThreadsScraper] = None
        self._current_screen: str = "feed"
        self._last_posts_by_code: dict[str, dict] = {}
        self._last_posts_by_id: dict[str, dict] = {}
        self._last_config_text = ""
        self._log_lines: list[str] = []

    # ── Compose ────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield ListView(
                    *[ListItem(Label(label)) for label, _ in self.NAV_ITEMS],
                    id="nav-list",
                )
            with Vertical(id="content"):
                yield FeedBrowser(classes="visible")
                yield PostDetail()
                yield ThreadExplorer()
                yield CountryChecker()
                yield EngagementStats()
                yield ConfigInfo()
        yield Footer()

    # ── Mount ──────────────────────────────────────────────────────────

    def on_mount(self) -> None:
        list_view = self.query_one("#nav-list", ListView)
        list_view.index = 0
        self._current_screen = ""  # reset so _show_screen("feed") runs
        self._show_screen("feed")
        self.run_worker(self._init_scraper(), exclusive=True)

    async def _init_scraper(self) -> None:
        config_status = self._get_widget("config", "config-status", StatusBar)
        config_status.message = "Bootstrapping scraper..."
        try:
            self._scraper = ThreadsScraper(concurrent=3)
            await self._scraper.init()
            config_status.message = "Scraper ready"
            self.call_later(self._deferred_config_info)
        except Exception as exc:
            config_status.message = f"Bootstrap failed: {exc}"
            self._log("config", f"Bootstrap error: {exc}")
            self._refresh_config_info()

    # ── Navigation ─────────────────────────────────────────────────────

    def action_nav(self, screen: str) -> None:
        self._show_screen(screen)

    async def on_key(self, event: events.Key) -> None:
        nav_keys = {
            "1": "feed",
            "2": "post",
            "3": "thread",
            "4": "country",
            "5": "stats",
            "6": "config",
        }
        screen = nav_keys.get(event.key) or nav_keys.get(event.character or "")
        if screen:
            event.stop()
            self._show_screen(screen)

    @on(ListView.Selected)
    def handle_nav_select(self, event: ListView.Selected) -> None:
        if 0 <= event.index < len(self.NAV_ITEMS):
            self._show_screen(self.NAV_ITEMS[event.index][1])

    def _show_screen(self, screen: str) -> None:
        if screen == self._current_screen:
            return
        content = self.query_one("#content", Vertical)
        for widget in content.children:
            if isinstance(widget, (FeedBrowser, PostDetail, ThreadExplorer, CountryChecker, EngagementStats, ConfigInfo)):
                widget.display = False
                widget.remove_class("visible")
        active = self._get_widget(screen)
        active.display = True
        active.add_class("visible")
        self._current_screen = screen

    def _get_widget(
        self, screen: str, child_id: Optional[str] = None, widget_type: type = Widget
    ):
        content = self.query_one("#content", Vertical)
        type_map: dict[str, type[Widget]] = {
            "feed": FeedBrowser,
            "post": PostDetail,
            "thread": ThreadExplorer,
            "country": CountryChecker,
            "stats": EngagementStats,
            "config": ConfigInfo,
        }
        widget_cls = type_map[screen]
        for w in content.children:
            if isinstance(w, widget_cls):
                if child_id:
                    return w.query_one(f"#{child_id}", widget_type)
                return w
        raise ValueError(f"Widget {screen} not found")

    def _log(self, screen: str, message: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{ts}] [{screen}] {message}"
        self._log_lines.append(line)
        try:
            log = self._get_widget("config", "config-log", RichLog)
            log.write(line)
        except Exception:
            pass

    @staticmethod
    def _export_path(filename: str) -> Path:
        return Path.cwd() / filename

    def _write_export(self, filename: str, content: str) -> Path:
        path = self._export_path(filename)
        path.write_text(content.rstrip() + "\n", encoding="utf-8")
        return path

    # ── Scraper helpers ────────────────────────────────────────────────

    @property
    def scraper(self) -> ThreadsScraper:
        if self._scraper is None:
            raise RuntimeError("Scraper not initialized — call init() first")
        return self._scraper

    @staticmethod
    def _extract_code(input_text: str) -> str:
        """Extract post code from various input formats."""
        text = input_text.strip()
        if "/t/" in text:
            text = text.split("/t/")[-1]
        return text.split("?")[0].split("#")[0].strip()

    async def _resolve_post(self, raw_input: str) -> dict | None:
        """Resolve a feed code or numeric post ID into a parsed post document."""
        value = self._extract_code(raw_input)
        if not value:
            return None

        if value in self._last_posts_by_id:
            return self._last_posts_by_id[value]
        if value in self._last_posts_by_code:
            return self._last_posts_by_code[value]

        if value.isdigit():
            detail = await self.scraper.fetch_post_detail(value)
            posts = self.scraper.parse_detail_thread_posts(detail, value)
            post = posts[0] if posts else {"id": value, "code": ""}
            self._remember_posts([post])
            return post

        posts = await self.scraper.crawl_pages(
            pages=1,
            first_per_page=25,
            enrich_counts=False,
            country="world",
            include_full_thread=False,
        )
        self._remember_posts(posts)
        for post in posts:
            if post.get("code") == value:
                return post
        return None

    def _remember_posts(self, posts: list[dict]) -> None:
        for post in posts:
            post_id = post.get("id")
            code = post.get("code")
            if post_id:
                self._last_posts_by_id[str(post_id)] = post
            if code:
                self._last_posts_by_code[str(code)] = post

    async def _resolve_posts(self, raw_values: list[str]) -> list[dict]:
        posts: list[dict] = []
        seen: set[str] = set()
        for raw in raw_values:
            post = await self._resolve_post(raw)
            if not post:
                continue
            key = str(post.get("id") or post.get("code") or raw)
            if key in seen:
                continue
            seen.add(key)
            posts.append(post)
        return posts

    # ── Config Info ────────────────────────────────────────────────────

    def _refresh_config_info(self) -> None:
        if self._scraper is None:
            text = "\n".join([
                "  Scraper is not ready yet.",
                "  Bootstrap is still running or failed to start.",
                "  Wait a moment, then press Refresh Bootstrap.",
            ])
            self._last_config_text = text
            self._get_widget("config", "config-info", Static).update(text)
            return

        scraper = self._scraper
        tokens = scraper.tokens
        info = [
            f"  Bootstrap strategy: {scraper.bootstrap_strategy}",
            f"  Base URL:          {scraper.base_url}",
            f"  LSD present:       {bool(tokens.lsd)}",
            f"  App ID:            {getattr(tokens, 'app_id', None) or '(from runtime headers)'}",
            f"  ASBD ID:           {getattr(tokens, 'asbd_id', None) or '(from runtime headers)'}",
            f"  Doc IDs loaded:    {len(getattr(scraper.registry, '_ids', {}))} queries",
            f"  Pagination vars:   {'yes' if tokens.feed_pagination_variables else 'no'}",
            f"  Seed vars:         {'yes' if tokens.feed_seed_variables else 'no'}",
            f"  Refresh key:       {tokens.refresh_key}",
            "",
            "  Note: Export buttons save text to plain files so it can be copied easily.",
        ]
        text = "\n".join(info)
        self._last_config_text = text
        self._get_widget("config", "config-info", Static).update(text)

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Feed Browser
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#feed-fetch")
    async def handle_feed_fetch(self) -> None:
        country_select = self._get_widget("feed", "feed-country", Select)
        country: str = country_select.value  # type: ignore[assignment]

        per_page_input = self._get_widget("feed", "feed-per-page", Input)
        pages_input = self._get_widget("feed", "feed-pages", Input)
        enrich_switch = self._get_widget("feed", "feed-enrich", Switch)
        full_thread_switch = self._get_widget("feed", "feed-full-thread", Switch)

        try:
            per_page = max(1, min(50, int(per_page_input.value)))
        except ValueError:
            per_page = 5
        try:
            pages = max(1, min(20, int(pages_input.value)))
        except ValueError:
            pages = 1

        status = self._get_widget("feed", "feed-status", StatusBar)
        table = self._get_widget("feed", "feed-table", DataTable)
        table.clear()

        status.message = f"Fetching feed: {country}..."
        self._log("feed", f"Fetching feed for {country} | per_page={per_page} pages={pages}")

        try:
            posts = await self.scraper.crawl_pages(
                pages=pages,
                first_per_page=per_page,
                enrich_counts=enrich_switch.value,
                country=country,
                include_full_thread=full_thread_switch.value,
            )
        except TransportError as exc:
            status.message = f"Error: {exc}"
            return

        self._remember_posts(posts)
        for post in posts:
            post_id = str(post.get("id") or "")
            code = post.get("code", "")
            author = (post.get("author") or {}).get("username", "")
            text = (post.get("text") or "")[:80]
            engagement = post.get("engagement") or {}
            likes = engagement.get("likes", 0)
            replies = engagement.get("replies", 0)
            taken = (post.get("taken_at") or "")[:10]
            table.add_row(post_id, code, author, text, str(likes), str(replies), taken)

        status.message = f"Done: {len(posts)} posts | {country}"
        self._log("feed", f"Feed {country}: {len(posts)} posts")

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Post Detail
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#detail-fetch")
    async def handle_detail_fetch(self) -> None:
        input_widget = self._get_widget("post", "detail-input", Input)
        raw = input_widget.value.strip()
        if not raw:
            return
        value = self._extract_code(raw)

        content = self._get_widget("post", "detail-content", VerticalScroll)
        status = self._get_widget("post", "detail-status", StatusBar)
        status.message = f"Resolving post: {value}..."

        try:
            post = await self._resolve_post(value)
            if post and post.get("id"):
                detail = await self.scraper.fetch_post_detail(str(post["id"]))
                parsed = self.scraper.parse_detail_thread_posts(detail, str(post["id"]))
                if parsed:
                    post = parsed[0]
                    self._remember_posts(parsed)
        except TransportError as exc:
            status.message = f"Error: {exc}"
            return

        await content.remove_children()
        if not post:
            content.mount(Static("No post data found. For code input, fetch Feed Browser first or paste a visible feed code."))
            status.message = "No post data found"
            return

        lines = self._format_post_detail(post)
        for line in lines:
            content.mount(Static(line))
        status.message = f"Loaded: {post.get('code') or post.get('id') or value}"

    @staticmethod
    def _format_post_detail(post: dict) -> list[str]:
        lines: list[str] = []
        lines.append(f"ID: {post.get('id', 'N/A')}")
        lines.append(f"Code: {post.get('code', 'N/A')}")
        lines.append(f"URL: {post.get('url', 'N/A')}")
        lines.append(f"Taken at: {post.get('taken_at', 'N/A')}")
        lines.append("")

        author = post.get("author") or {}
        lines.append("─── Author ───")
        lines.append(f"  Username: {author.get('username', 'N/A')}")
        lines.append(f"  Full name: {author.get('full_name', 'N/A')}")
        lines.append(f"  Verified: {author.get('is_verified', False)}")
        lines.append("")

        text = post.get("text")
        if text:
            lines.append("─── Text ───")
            for tline in text.split("\n"):
                lines.append(f"  {tline}")
            lines.append("")

        media = post.get("media") or {}
        lines.append("─── Media ───")
        lines.append(f"  Kind: {media.get('kind', 'text')}")
        lines.append(f"  Type code: {media.get('type_code', 'N/A')}")
        images = media.get("images") or []
        if images:
            lines.append(f"  Images ({len(images)}):")
            for img in images[:3]:
                lines.append(f"    {img}")
        videos = media.get("videos") or []
        if videos:
            lines.append(f"  Videos ({len(videos)}):")
            for vid in videos[:3]:
                lines.append(f"    {vid}")
        lines.append("")

        eng = post.get("engagement") or {}
        lines.append("─── Engagement ───")
        lines.append(f"  Likes: {eng.get('likes', 0)}")
        lines.append(f"  Replies: {eng.get('replies', 0)}")
        lines.append(f"  Reposts: {eng.get('reposts', 0)}")
        lines.append(f"  Reshares: {eng.get('reshares', 0)}")
        lines.append(f"  Quotes: {eng.get('quotes', 0)}")
        lines.append("")

        thread = post.get("thread") or {}
        lines.append("─── Thread ───")
        lines.append(f"  Thread ID: {thread.get('id', 'N/A')}")
        lines.append(f"  Part: {thread.get('item_index', '?')}/{thread.get('item_total', '?')}")
        lines.append(f"  Is multi-item: {thread.get('is_multi_item', False)}")

        quoted = post.get("quoted_post")
        if quoted:
            lines.append("")
            lines.append("─── Quoted Post ───")
            qauthor = quoted.get("author") or {}
            lines.append(f"  Author: {qauthor.get('username', 'N/A')}")
            qtext = (quoted.get("text") or "")[:120]
            lines.append(f"  Text: {qtext}")

        return lines

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Thread Explorer
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#thread-expand")
    async def handle_thread_expand(self) -> None:
        input_widget = self._get_widget("thread", "thread-input", Input)
        raw = input_widget.value.strip()
        if not raw:
            return
        value = self._extract_code(raw)

        status = self._get_widget("thread", "thread-status", StatusBar)
        table = self._get_widget("thread", "thread-table", DataTable)
        table.clear()

        status.message = f"Expanding thread: {value}..."
        try:
            post = await self._resolve_post(value)
            if not post:
                status.message = "No post found"
                return
            expanded = await self.scraper.expand_full_thread(post)
            self._remember_posts(expanded)
        except TransportError as exc:
            status.message = f"Error: {exc}"
            return

        for i, post in enumerate(expanded, 1):
            code_p = post.get("code", "")
            author = (post.get("author") or {}).get("username", "")
            text = (post.get("text") or "")[:80]
            eng = post.get("engagement") or {}
            table.add_row(
                str(i), code_p, author, text,
                str(eng.get("likes", 0)), str(eng.get("replies", 0)),
            )

        status.message = f"Done: {len(expanded)} thread parts"

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Country Checker
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#country-check-run")
    async def handle_country_check(self) -> None:
        list_input = self._get_widget("country", "country-list-input", Input)
        per_input = self._get_widget("country", "country-per-page", Input)
        progress = self._get_widget("country", "country-progress", ProgressBar)
        table = self._get_widget("country", "country-table", DataTable)
        status = self._get_widget("country", "country-status", StatusBar)
        table.clear()

        countries = [c.strip() for c in list_input.value.split(",") if c.strip()]
        try:
            per_country = max(1, min(10, int(per_input.value)))
        except ValueError:
            per_country = 3

        progress.display = True
        total = len(countries)
        status.message = f"Checking {total} countries..."

        for i, country in enumerate(countries):
            progress.update(total=total, progress=i)
            status.message = f"Checking {country} ({i+1}/{total})..."

            try:
                posts = await self.scraper.crawl_pages(
                    pages=1,
                    first_per_page=per_country,
                    enrich_counts=False,
                    country=country,
                    include_full_thread=False,
                )
                if posts:
                    sample = (posts[0].get("text") or "")[:60]
                    table.add_row(country, "OK", str(len(posts)), sample)
                else:
                    table.add_row(
                        country,
                        "NO CONTENT",
                        "0",
                        "Valid ISO code, but Threads returned no public feed content.",
                    )
            except TransportError as exc:
                table.add_row(
                    country,
                    "NO CONTENT",
                    "0",
                    f"Valid ISO code, but Threads rejected this feed: {str(exc)[:40]}",
                )
            except Exception as exc:
                table.add_row(country, f"ERROR: {type(exc).__name__}", "-", str(exc)[:60])

        progress.update(total=total, progress=total)
        progress.display = False
        status.message = f"Done: {total} countries checked"
        self._log("country", f"Checked {total} countries")

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Engagement Stats
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#stats-fetch")
    async def handle_stats_fetch(self) -> None:
        input_widget = self._get_widget("stats", "stats-input", Input)
        raw = input_widget.value.strip()
        if not raw:
            return
        values = [self._extract_code(c) for c in raw.split(",") if c.strip()]

        status = self._get_widget("stats", "stats-status", StatusBar)
        table = self._get_widget("stats", "stats-table", DataTable)
        table.clear()

        status.message = f"Resolving {len(values)} posts..."
        try:
            posts = await self._resolve_posts(values)
            post_ids = [str(post["id"]) for post in posts if post.get("id")]
            counts = await self.scraper.fetch_post_counts(post_ids) if post_ids else {}
        except TransportError as exc:
            status.message = f"Error: {exc}"
            return

        for post in posts:
            post_id = str(post.get("id") or "")
            code = post.get("code", "")
            stats = counts.get(post_id) or post.get("engagement") or {}
            table.add_row(
                post_id,
                code,
                str(stats.get("likes", 0)),
                str(stats.get("replies", 0)),
                str(stats.get("reposts", 0)),
                str(stats.get("reshares", 0)),
                str(stats.get("quotes", 0)),
            )

        status.message = f"Done: {len(posts)} posts"

    # ═══════════════════════════════════════════════════════════════════════
    # SCREEN: Config & Info
    # ═══════════════════════════════════════════════════════════════════════

    @on(Button.Pressed, "#config-refresh")
    async def handle_config_refresh(self) -> None:
        status = self._get_widget("config", "config-status", StatusBar)
        status.message = "Refreshing bootstrap..."
        self._log("config", "Refresh bootstrap started")
        try:
            await self.scraper._refresh_tokens_and_docs()
            self._refresh_config_info()
            self._get_widget("config", "config-last-refresh", Label).update(
                f"  Last refresh: {datetime.now(timezone.utc).isoformat()}"
            )
            status.message = "Bootstrap refreshed"
            self._log("config", "Bootstrap refreshed successfully")
        except Exception as exc:
            status.message = f"Refresh failed: {exc}"
            self._log("config", f"Refresh failed: {exc}")

    @on(Button.Pressed, "#config-export")
    def handle_config_export(self) -> None:
        status = self._get_widget("config", "config-status", StatusBar)
        if not self._last_config_text:
            self._refresh_config_info()
        path = self._write_export("tui_config.txt", self._last_config_text or "No config available")
        status.message = f"Config exported: {path}"
        self._log("config", f"Config exported to {path}")

    @on(Button.Pressed, "#config-export-log")
    def handle_config_export_log(self) -> None:
        status = self._get_widget("config", "config-status", StatusBar)
        content = "\n".join(self._log_lines) or "No log entries yet"
        path = self._write_export("tui_log.txt", content)
        status.message = f"Log exported: {path}"
        self._log("config", f"Log exported to {path}")

    @on(Button.Pressed, "#config-clear")
    async def handle_config_clear(self) -> None:
        status = self._get_widget("config", "config-status", StatusBar)
        log = self._get_widget("config", "config-log", RichLog)
        log.clear()
        self._log_lines.clear()
        log.write("─ Log cleared ─")
        status.message = "Log cleared"

    def _deferred_config_info(self) -> None:
        self._refresh_config_info()


# ── Entry Point ────────────────────────────────────────────────────────────

def main() -> None:
    app = ThreadsTUI()
    app.run()
