"""Shared Quiet Bench screen shell and chrome helpers."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from aeh.cli.ui.quiet.format import one_line, truncate
from aeh.cli.ui.quiet.widgets import ActiveRunStrip


class QuietScreen(Screen[None]):
    """One Quiet Bench work surface with fixed title and footer hint lines."""

    place_id: str = ""
    screen_label: str = ""
    scroll_body: bool = True
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "back", "Back", show=False),
    ]

    def title_text(self) -> str:
        return f"EVAN / {self.screen_label}"

    def footer_text(self, width: int) -> str:
        compact = width < 100
        if compact:
            return "F2/Ctrl+P Places  ? Help  q Quit"
        return "Ctrl+P/F2 Places   ? Help   q Quit"

    def compose(self) -> ComposeResult:
        yield Static(
            self.title_text(),
            id="titlebar",
            classes="quiet-title",
            markup=False,
        )
        yield ActiveRunStrip()
        body_class = "quiet-body-scroll" if self.scroll_body else "quiet-body"
        container = VerticalScroll if self.scroll_body else Vertical
        with container(id="body", classes=body_class):
            yield from self.compose_body()
        yield Static(
            self.footer_text(self.app.size.width),
            id="footer-hints",
            classes="quiet-footer",
            markup=False,
        )

    def compose_body(self) -> ComposeResult:
        yield Static("", classes="section-note", markup=False)

    def on_mount(self) -> None:
        self.refresh_chrome()

    def on_resize(self, event: object) -> None:
        del event
        self.refresh_chrome()
        self.handle_resize()

    def handle_resize(self) -> None:
        """Screen-specific resize hook."""

    def refresh_chrome(self) -> None:
        try:
            width = self.app.size.width
            title = truncate(self.title_text(), max(10, width - 2))
            self.query_one("#titlebar", Static).update(title)
            self.query_one("#footer-hints", Static).update(
                self.footer_text(width)
            )
            strip = self.query_one("#active-run-strip", ActiveRunStrip)
            self.app.apply_active_run_strip(strip)
        except Exception:  # noqa: BLE001 - chrome may not be mounted yet
            return

    def action_back(self) -> None:
        self.app.navigate_to("home")  # type: ignore[attr-defined]

    def describe_place(self) -> str:
        return one_line(self.title_text())
