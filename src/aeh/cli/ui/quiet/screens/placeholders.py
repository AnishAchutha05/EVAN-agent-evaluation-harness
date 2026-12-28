"""Explicit M1 placeholders for screens not yet implemented."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Static

from aeh.cli.ui.quiet.screens.base import QuietScreen


class PlaceholderScreen(QuietScreen):
    place_id = "placeholder"
    screen_label = "Placeholder"
    unavailable_message = "This screen is not available in M1."

    def compose_body(self) -> ComposeResult:
        yield Static(
            "UNAVAILABLE IN M1\n\n" + self.unavailable_message,
            classes="panel placeholder-panel",
            markup=False,
        )

    def footer_text(self, width: int) -> str:
        if width < 100:
            return "Esc Home  F2/Ctrl+P Places  ? Help  q Quit"
        return "Esc Home   Ctrl+P/F2 Places   ? Help   q Quit"


class HomeScreen(PlaceholderScreen):
    place_id = "home"
    screen_label = "Home & Readiness"
    unavailable_message = (
        "Provider and model setup, explicit readiness checks and recent-run "
        "actions are not enabled in this build.\n\n"
        "This screen never sends an inference request. Use Ctrl+P (or F2 in VS "
        "Code terminal) to open Runs and inspect read-only history."
    )

    def action_back(self) -> None:
        return


class ExportScreen(PlaceholderScreen):
    place_id = "export"
    screen_label = "Export"
    unavailable_message = (
        "Export is not enabled in this build.\n\n"
        "Nothing is written. Resume and export actions remain unavailable in M1."
    )
