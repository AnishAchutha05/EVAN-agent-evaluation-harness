import asyncio

from aeh.cli.ui.app import EvanApp, HelpScreen, LandingScreen, SessionsScreen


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


def test_tui_save_overrides_does_not_overwrite_existing_manifest(tmp_path) -> None:
    from pathlib import Path

    from aeh.runner.run_store import RunLock

    results_root = tmp_path / "results"
    config = tmp_path / "ui.yaml"
    tasks = Path(__file__).parents[2] / "fixtures" / "tasks.json"
    config.write_text(
        f"seed: 0\nruns: 1\ntasks: {tasks}\nresults_root: {results_root}\n",
        encoding="utf-8",
    )
    run_dir = results_root / "existing-run"
    run_dir.mkdir(parents=True)
    manifest = run_dir / "manifest.json"
    manifest.write_text('{"run_id": "existing-run", "seed": 0}', encoding="utf-8")
    before = manifest.read_bytes()

    async def run() -> None:
        app = EvanApp(config_path=str(config), session="existing-run")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.save_params_form()
            await pilot.pause()

    asyncio.run(run())
    assert manifest.read_bytes() == before
    with RunLock(results_root, "existing-run"):
        pass
