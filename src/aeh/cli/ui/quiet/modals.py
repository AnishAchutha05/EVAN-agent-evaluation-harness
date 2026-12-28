"""Keyboard-safe modal dialogs for Quiet Bench."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from aeh.cli.ui.quiet.state import PLACES


class QuietModal(ModalScreen[Any]):
    """Modal screen with trapped focus and explicit cancel."""

    BINDINGS = [  # noqa: RUF012
        Binding("escape", "cancel", "Close", show=False),
        Binding("q", "cancel", "Close", show=False),
        Binding("tab", "cycle_focus_next", "Next", show=False),
        Binding("shift+tab", "cycle_focus_previous", "Previous", show=False),
    ]

    def modal_focusables(self) -> list[Any]:
        widgets = list(self.query("OptionList, Button"))
        return [
            widget
            for widget in widgets
            if getattr(widget, "can_focus", False)
            and getattr(widget, "display", True)
            and not getattr(widget, "disabled", False)
        ]

    def on_mount(self) -> None:
        self.trap_focus(True)
        focusables = self.modal_focusables()
        if focusables:
            focusables[0].focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_cycle_focus_next(self) -> None:
        self._cycle_focus(1)

    def action_cycle_focus_previous(self) -> None:
        self._cycle_focus(-1)

    def _cycle_focus(self, step: int) -> None:
        focusables = self.modal_focusables()
        if not focusables:
            return
        current = self.app.focused
        try:
            index = focusables.index(current)
        except ValueError:
            index = 0 if step > 0 else len(focusables) - 1
        else:
            index = (index + step) % len(focusables)
        focusables[index].focus()


class PlacesModal(QuietModal):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "cancel", "Close", show=False),
        Binding("q", "cancel", "Close", show=False),
        Binding("ctrl+p", "cancel", "Close", show=False),
        Binding("tab", "cycle_focus_next", "Next", show=False),
        Binding("shift+tab", "cycle_focus_previous", "Previous", show=False),
    ]

    def __init__(self, current_place: str | None = None) -> None:
        super().__init__()
        self.current_place = current_place

    def compose(self) -> ComposeResult:
        with Vertical(classes="quiet-modal-box"):
            yield Static("PLACES", classes="modal-title", markup=False)
            yield Static(
                "Choose a destination. Unavailable entries open an explicit placeholder.",
                classes="modal-subtitle",
                markup=False,
            )
            options = []
            for place in PLACES:
                suffix = (
                    f"  [{place.unavailable_note}]"
                    if place.unavailable_note
                    else ""
                )
                options.append(Option(place.title + suffix, id=place.place_id))
            yield OptionList(
                *options,
                id="places-options",
                markup=False,
            )
            yield Button("Close", id="places-close")

    def on_mount(self) -> None:
        super().on_mount()
        option_list = self.query_one("#places-options", OptionList)
        target_index = 0
        if self.current_place:
            for index, place in enumerate(PLACES):
                if place.place_id == self.current_place:
                    target_index = index
                    break
        option_list.highlighted = target_index
        option_list.focus()

    def on_option_list_option_selected(
        self, event: OptionList.OptionSelected
    ) -> None:
        self.dismiss(event.option.id)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "places-close":
            self.dismiss(None)


class HelpModal(QuietModal):
    HELP_TEXT = (
        "KEYBOARD\n\n"
        "  Ctrl+P    Places menu\n"
        "  ?         Help (this panel)\n"
        "  q         Quit\n"
        "  Esc       Return / close dialog\n"
        "  Enter     Open selected item\n"
        "  /         Filter where available\n"
        "  r         Rescan run history\n"
        "  F         Toggle full IDs in Run Detail\n"
        "  1 / 2 / 3 Switch Run Detail views\n"
        "  Ctrl+R    Preview plan (Designer)\n"
        "  Ctrl+G    Plan Review (Designer)\n"
        "  Ctrl+D    Toggle full details (Designer/Plan Review)\n"
        "  PgUp/PgDn Scroll detail or lists\n\n"
        "Available now: Runs/Run Detail (read-only), Designer preview,\n"
        "Plan Review (confirmation tiers, launch disabled).\n"
        "Unavailable: launch, inference checks, live monitoring, resume,\n"
        "metrics, evidence access and export.\n"
        "No files are written by inspection/preview screens."
    )

    def compose(self) -> ComposeResult:
        with Vertical(classes="quiet-modal-box"):
            yield Static(self.HELP_TEXT, id="help-text", markup=False)
            yield Button("Close", id="help-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "help-close":
            self.dismiss(None)
