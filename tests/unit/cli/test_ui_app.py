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
