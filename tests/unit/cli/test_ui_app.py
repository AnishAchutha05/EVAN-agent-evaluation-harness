import asyncio
import json
import threading

import pytest

from aeh.architectures.base import Message
from aeh.cli.ui.app import (
    EvanApp,
    HelpScreen,
    LandingScreen,
    ModelsScreen,
    ReportScreen,
    SessionsScreen,
)


def test_saved_session_opens_report_and_can_be_reopened_from_sessions(tmp_path) -> None:
    root = tmp_path / "results"
    run_dir = root / "saved-local-run"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": run_dir.name, "provider": "lumina_edge"}))
    config = tmp_path / "local.yaml"
    config.write_text(f"tasks: configs/tasks/pilot_tasks.json\nresults_root: {root}\n")

    async def run() -> None:
        app = EvanApp(config_path=str(config), session=run_dir.name)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, ReportScreen)
            assert "saved-local-run" in str(app.screen.query_one("#report_summary").content)
            assert app.screen.query_one("#metrics_table").row_count == 15
            assert str(app.screen.query_one("#report_demo_badge").content) == ""
            await pilot.press("ctrl+q")
            await pilot.press("f2")
            await pilot.pause()
            assert isinstance(app.screen, SessionsScreen)
            app.screen.query_one("#sessions_table").focus()
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, ReportScreen)
            assert app.last_run_dir == run_dir

    asyncio.run(run())


def test_ui_uses_configured_local_provider_and_can_select_demo(tmp_path, monkeypatch) -> None:
    config = tmp_path / "local.yaml"
    config.write_text(
        "tasks: configs/tasks/pilot_tasks.json\nprovider: lumina_edge\n"
        "model: local-test-model\nbase_url: http://127.0.0.1:8090/v1\n"
        "timeout_s: 180.5\nretries: 0\n"
    )
    calls = []
    sentinel = object()

    def factory(*args, **kwargs):
        calls.append((args, kwargs))
        return sentinel

    monkeypatch.setattr("aeh.providers.factory.build_provider", factory)
    app = EvanApp(config_path=str(config))
    app.load_state()
    assert not app.is_demo_model
    assert app.selected_backend_name == "lumina_edge"
    assert app._create_selected_model() is sentinel
    assert calls == [(("lumina_edge", "local-test-model"), {
        "base_url": "http://127.0.0.1:8090/v1", "api_key": None,
        "timeout_s": 180.5, "retries": 0,
    })]
    async def select_demo() -> None:
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" not in badge
            app.select_demo_model()
            assert app._create_selected_model() is None
            assert app.is_demo_model
            app.select_configured_provider()
            assert app._create_selected_model() is sentinel
            assert not app.is_demo_model

    asyncio.run(select_demo())


def test_configured_provider_error_is_not_replaced_by_demo(monkeypatch) -> None:
    def factory(*args, **kwargs):
        raise ValueError("invalid local provider configuration")

    monkeypatch.setattr("aeh.providers.factory.build_provider", factory)
    app = EvanApp()
    app.config = {"model": "local-test-model"}
    app.selected_provider = "lumina_edge"
    with pytest.raises(ValueError, match="invalid local provider"):
        app._create_selected_model()


@pytest.mark.parametrize("connection_type", ["provider", "port"])
def test_model_connection_passes_typed_messages(connection_type, monkeypatch) -> None:
    received = []
    completed = threading.Event()

    class TestProvider:
        def complete(self, messages, **kwargs):
            received.extend(messages)
            completed.set()
            return type("Response", (), {"text": "OK", "error": None, "model": "test-model"})()

    if connection_type == "provider":
        monkeypatch.setattr(
            "aeh.providers.factory.build_provider",
            lambda *args, **kwargs: TestProvider(),
        )
    else:
        monkeypatch.setattr("aeh.cli.app._load_port", lambda target: TestProvider())
    app = EvanApp()
    app.config = {"timeout_s": 1}
    app.selected_provider = "openai"
    app.selected_model_name = "test-model"
    if connection_type == "port":
        app.selected_port = "dummy:Port"

    async def run() -> None:
        async with app.run_test(size=(120, 40)) as pilot:
            app.switch_screen("models")
            await pilot.pause()
            assert isinstance(app.screen, ModelsScreen)
            app.test_model_connection()
            assert await asyncio.to_thread(completed.wait, 2)
            await pilot.pause()

    asyncio.run(run())
    assert len(received) == 1
    assert received[0] == Message(role="user", content="Reply with the word OK only.")


def test_app_starts_and_switches_screens() -> None:
    async def run() -> None:
        app = EvanApp(config_path="configs/pilot.yaml")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, LandingScreen)
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, HelpScreen)
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert isinstance(app.screen, LandingScreen)
            await pilot.press("f2")
            await pilot.pause()
            assert isinstance(app.screen, SessionsScreen)

    asyncio.run(run())


def test_ui_command_respects_no_ui_env(monkeypatch) -> None:
    from typer.testing import CliRunner

    from aeh.cli.app import app

    runner = CliRunner()
    monkeypatch.setenv("EVAN_NO_UI", "1")
    result = runner.invoke(app, ["ui"])
    assert result.exit_code == 0
    assert "UI disabled" in result.stdout


def test_demo_badge_and_key_not_rendered(monkeypatch) -> None:
    async def run() -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "SUPERSECRET123")
        app = EvanApp(config_path="configs/pilot.yaml")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            def all_text() -> str:
                parts = []
                for w in app.query("Static"):
                    try:
                        parts.append(str(getattr(w, "content", "")))
                    except Exception:  # noqa: BLE001,S110
                        pass
                    try:
                        v = getattr(w, "visual", None)
                        if hasattr(v, "plain"):
                            parts.append(str(v.plain))
                    except Exception:  # noqa: BLE001,S110
                        pass
                return "\n".join(parts)

            # Default: no silent demo model; no secrets rendered.
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" not in badge
            assert "SUPERSECRET123" not in all_text()

            # If demo mode is explicitly enabled, badge is shown (and still no secrets).
            app.is_demo_model = True
            app.refresh_landing()
            await pilot.pause()
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" in badge
            assert "SUPERSECRET123" not in all_text()

    import asyncio
    asyncio.run(run())


def test_landing_contains_expected_strings() -> None:
    async def run() -> None:
        app = EvanApp(config_path="configs/pilot.yaml")
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            # No silent demo model by default.
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" not in badge
            # command preview exists and has content
            preview = str(app.screen.query_one("#command_preview").content)
            assert "aeh run" in preview.lower() or "config" in preview.lower()
            # status line present
            status = str(app.screen.query_one("#statusline").content)
            assert "SESSION" in status
            assert "BACKEND" in status

    asyncio.run(run())


def test_ui_request_options_apply_to_actual_provider(tmp_path) -> None:
    config = tmp_path / 'local.yaml'
    config.write_text(
        'tasks: configs/tasks/pilot_tasks.json\nprovider: lumina_edge\n'
        'model: local-test\ntimeout_s: 90.5\nretries: 1\n'
    )

    async def run() -> None:
        app = EvanApp(config_path=str(config))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.action_show_params()
            await pilot.pause()
            assert app.screen.query_one('#p_temp').value == '0.0'
            assert app.screen.query_one('#p_timeout').value == '90.5'
            assert app.screen.query_one('#p_retries').value == '1'
            app.screen.query_one('#p_timeout').value = '240.5'
            app.screen.query_one('#p_retries').value = '0'
            app.apply_params_form()
            assert not app.params_invalid
            assert 'timeout' not in app.config
            provider = app._create_selected_model()
            assert provider.timeout_s == 240.5
            assert provider.retries == 0
            app.screen.query_one('#p_timeout').value = 'nan'
            app.apply_params_form()
            assert app.params_invalid
            assert app._create_selected_model().timeout_s == 240.5

    asyncio.run(run())
