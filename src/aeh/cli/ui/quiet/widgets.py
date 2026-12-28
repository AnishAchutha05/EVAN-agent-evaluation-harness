"""Reusable Quiet Bench widgets."""

from __future__ import annotations

from textual.widgets import Static

from aeh.cli.ui.quiet.format import redact


class ActiveRunStrip(Static):
    """Reserved persistent active-run strip.

    M1 does not enable launching, so this stays hidden unless a future caller
    explicitly supplies verified active-job state.
    """

    def __init__(self) -> None:
        super().__init__(
            "",
            id="active-run-strip",
            classes="active-run-strip",
            markup=False,
        )
        self.display = False

    def set_active(self, summary: str) -> None:
        self.update(redact(summary))
        self.display = True

    def clear_active(self) -> None:
        self.update("")
        self.display = False
