import asyncio
import json

import pytest

from aeh.cli.ui.app import EvanApp, HelpScreen, LandingScreen, ReportScreen, SessionsScreen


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

            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" in badge
            assert "SUPERSECRET123" not in all_text()

            app.is_demo_model = False
            app.selected_backend_name = "fake"
            app.selected_model_name = "fake"
            app.refresh_landing()
            await pilot.pause()
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" not in badge
            assert "SUPERSECRET123" not in all_text()

    import asyncio
    asyncio.run(run())


def test_landing_contains_expected_strings() -> None:
    async def run() -> None:
        app = EvanApp(config_path="configs/pilot.yaml")
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            # Check key widgets exist / content is present
            badge = str(app.screen.query_one("#demo_badge").content)
            assert "DEMO MODEL" in badge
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


def test_saving_ui_parameters_preserves_experiment_manifest(tmp_path):
    run_dir = tmp_path / "saved"
    run_dir.mkdir()
    manifest = run_dir / "manifest.json"
    original = '{"provider":"lumina_edge","model":"original"}'
    manifest.write_text(original)
    app = EvanApp()
    app.session = "saved"
    app.config = {"results_root": str(tmp_path)}
    app.save_params_form()
    assert manifest.read_text() == original
    assert (run_dir / "parameter-overrides.json").is_file()


def test_ui_csv_export_uses_real_metric_report(tmp_path, monkeypatch):
    import csv

    from aeh.metrics.base import MetricResult
    app = EvanApp()
    app.last_run_dir = tmp_path
    sample = MetricResult("TSR", 50.0, "percent", "higher_is_better", "evaluated",
                          numerator=1, denominator=2)
    monkeypatch.setattr("aeh.reporting.run_report.build_report", lambda root: {"stateful": [sample]})
    monkeypatch.setattr(app, "notify", lambda *args, **kwargs: None)
    app.action_export_csv()
    rows = list(csv.DictReader((tmp_path / "metrics.csv").open()))
    assert rows[0]["name"] == "TSR"
    assert float(rows[0]["value"]) == 50.0
    assert rows[0]["status"] == "evaluated"
    assert (tmp_path / "metrics.json").is_file()


def test_starting_benchmark_from_home_mounts_screen_and_prevents_duplicate_workers(
    tmp_path, monkeypatch,
):
    import threading

    from aeh.cli.ui.app import RunScreen
    from aeh.runner.orchestrator import run_plan as real_run_plan

    config = tmp_path / "demo.yaml"
    config.write_text(
        "tasks: tests/fixtures/tasks.json\nprovider: fake\n"
        f"architectures: [stateful]\nruns: 1\nresults_root: {tmp_path / 'results'}\n"
    )
    entered, release = threading.Event(), threading.Event()
    calls = []

    def run_plan(*args, **kwargs):
        calls.append(kwargs["run_id"])
        entered.set()
        assert release.wait(timeout=10)
        return real_run_plan(*args, **kwargs)

    monkeypatch.setattr("aeh.cli.ui.app.run_plan", run_plan)

    async def run():
        app = EvanApp(config_path=str(config))
        async with app.run_test(size=(120, 40)) as pilot:
            try:
                await pilot.pause()
                app.action_run_bench()
                for _ in range(100):
                    await pilot.pause(0.02)
                    if entered.is_set():
                        break
                assert entered.is_set()
                assert isinstance(app.screen, RunScreen)
                assert app._benchmark_running
                app.action_run_bench()
                assert len(calls) == 1
                release.set()
                for _ in range(200):
                    await pilot.pause(0.02)
                    if not app._benchmark_running:
                        break
                assert not app._benchmark_running
                await pilot.pause()
                assert isinstance(app.screen, ReportScreen)
                assert app.screen.query_one("#metrics_table").row_count == 15
                assert (app.last_run_dir / "tasks.snapshot.json").is_file()
            finally:
                release.set()

    asyncio.run(run())


def test_ui_tests_mount_screen_reject_duplicate_start_and_display_failure(monkeypatch):
    import threading
    from types import SimpleNamespace

    from aeh.cli.ui.app import TestsScreen

    entered, release = threading.Event(), threading.Event()
    calls = []

    def execute(cmd, **kwargs):
        calls.append(cmd)
        entered.set()
        assert release.wait(timeout=10)
        return SimpleNamespace(returncode=1, stdout="check failed", stderr="")

    monkeypatch.setattr("aeh.cli.ui.app.subprocess.run", execute)

    async def run():
        app = EvanApp()
        async with app.run_test(size=(120, 40)) as pilot:
            try:
                await pilot.pause()
                app.action_run_tests()
                for _ in range(100):
                    await pilot.pause(0.02)
                    if entered.is_set():
                        break
                assert isinstance(app.screen, TestsScreen)
                assert entered.is_set()
                app.action_run_tests()
                release.set()
                for _ in range(100):
                    await pilot.pause(0.02)
                    if not app._tests_running:
                        break
                assert not app._tests_running
                assert len(calls) == 2
                assert "not live" in calls[0]
                assert "Failed" in str(app.screen.query_one("#tests_status").content)
            finally:
                release.set()

    asyncio.run(run())


def test_trace_browser_shows_selected_run_and_every_trace(tmp_path):
    from textual.widgets import Tree

    config = tmp_path / "browse.yaml"
    root = tmp_path / "results"
    config.write_text(f"tasks: tests/fixtures/tasks.json\nresults_root: {root}\n")
    for index in range(22):
        (root / f"old-{index:02d}").mkdir(parents=True)
    selected = root / "a-selected-run"
    traces = selected / "traces" / "stateful" / "task"
    traces.mkdir(parents=True)
    for index in range(201):
        (traces / f"run{index}.clean.json").write_text("{}")

    async def run():
        app = EvanApp(config_path=str(config))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.last_run_dir = selected
            app.action_show_traces()
            await pilot.pause()
            tree = app.screen.query_one("#trace_tree", Tree)
            assert len(tree.root.children) == 23
            first = tree.root.children[0]
            assert first.data == ("run", selected)
            assert len(first.children) == 201
    asyncio.run(run())


def test_ui_benchmark_failure_is_visible_and_releases_worker_guard(tmp_path, monkeypatch):
    config = tmp_path / "demo.yaml"
    config.write_text(
        "tasks: tests/fixtures/tasks.json\nprovider: fake\n"
        f"architectures: [stateful]\nruns: 1\nresults_root: {tmp_path / 'results'}\n"
    )

    def fail(*args, **kwargs):
        raise RuntimeError("simulated runner failure")

    monkeypatch.setattr("aeh.cli.ui.app.run_plan", fail)

    async def run():
        app = EvanApp(config_path=str(config))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.action_run_bench()
            for _ in range(100):
                await pilot.pause(0.02)
                widgets = list(app.screen.query("#run_status"))
                if widgets and "Run failed" in str(widgets[0].content):
                    break
            assert "simulated runner failure" in str(widgets[0].content)
            assert not app._benchmark_running
            assert app.last_run_dir is None
            assert len(list((tmp_path / "results").glob("*/manifest.json"))) == 1
    asyncio.run(run())
