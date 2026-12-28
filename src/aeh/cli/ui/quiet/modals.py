"""Keyboard-safe modal dialogs for Quiet Bench."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from aeh.cli.ui.quiet.format import redact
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
        Binding("f2", "cancel", "Close", show=False),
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


class CancelRunModal(QuietModal):
    """Confirm cooperative cancellation of the active in-session run."""

    def __init__(self, summary: str) -> None:
        super().__init__()
        self.summary = summary

    def compose(self) -> ComposeResult:
        with Vertical(classes="quiet-modal-box"):
            yield Static("REQUEST CANCELLATION", classes="modal-title", markup=False)
            yield Static(
                redact(self.summary)
                + "\n\n"
                "Cancellation is cooperative: the current execution or model call may "
                "finish first. The final state will be shown in Live Monitor.",
                classes="modal-subtitle",
                markup=False,
            )
            yield Button("Keep running", id="cancel-stay", variant="primary")
            yield Button("Request cancellation", id="cancel-confirm")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-confirm":
            self.dismiss(True)
        elif event.button.id == "cancel-stay":
            self.dismiss(False)


class QuitActiveRunModal(QuietModal):
    """Warn before quitting while an in-session run is still active."""

    def __init__(self, summary: str) -> None:
        super().__init__()
        self.summary = summary

    def compose(self) -> ComposeResult:
        with Vertical(classes="quiet-modal-box"):
            yield Static("RUN STILL ACTIVE", classes="modal-title", markup=False)
            yield Static(
                redact(self.summary)
                + "\n\n"
                "Quitting stops this in-process runner. Cancellation is cooperative and "
                "only takes effect between executions. Persisted artifacts may show a "
                "partial or interrupted run and remain inspectable on the next launch.",
                classes="modal-subtitle",
                markup=False,
            )
            yield Button("Return to app", id="quit-stay", variant="primary")
            yield Button("Quit anyway", id="quit-force")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "quit-force":
            self.dismiss(True)
        elif event.button.id == "quit-stay":
            self.dismiss(False)


class HelpModal(QuietModal):
    HELP_TEXT = (
        "KEYBOARD\n\n"
        "  Ctrl+P/F2 Places menu (F2 works in VS Code terminal)\n"
        "  ?         Help (this panel)\n"
        "  q         Quit (confirms while a run is active)\n"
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
        "Available now: Runs/Run Detail overview (read-only), Designer preview,\n"
        "Plan Review launch, and Live Monitor with cooperative cancellation.\n"
        "Unavailable: Home readiness checks, metrics, evidence access, export,\n"
        "resume and provider/model setup checks.\n"
        "Preview/inspection screens do not write artifacts; launching creates a\n"
        "normal run directory through the existing execution service."
    )

    def compose(self) -> ComposeResult:
        with Vertical(classes="quiet-modal-box"):
            yield Static(self.HELP_TEXT, id="help-text", markup=False)
            yield Button("Close", id="help-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "help-close":
            self.dismiss(None)
