"""Reusable Quiet Bench widgets."""

from __future__ import annotations

from textual.widgets import Static

from aeh.cli.ui.quiet.format import redact, truncate


class ActiveRunStrip(Static):
    """Persistent strip for verified in-session run state; hidden when none."""

    def __init__(self) -> None:
        super().__init__(
            "",
            id="active-run-strip",
            classes="active-run-strip",
            markup=False,
        )
        self.display = False

    def set_active(self, summary: str, *, width: int | None = None) -> None:
        text = redact(summary)
        if width is not None:
            text = truncate(text, max(1, width))
        self.update(text)
        self.display = True

    def clear_active(self) -> None:
        self.update("")
        self.display = False
