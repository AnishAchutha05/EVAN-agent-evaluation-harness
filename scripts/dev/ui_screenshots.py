"""Generate UI screenshots (SVG) for review.

Run: python scripts/dev/ui_screenshots.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from aeh.cli.ui.app import EvanApp


async def main() -> None:
    out = Path("docs/design")
    out.mkdir(parents=True, exist_ok=True)
    size = (140, 45)
    print(f"terminal size: {size[0]}x{size[1]}")

    app = EvanApp(config_path="configs/pilot.yaml")
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        (out / "ui_landing.svg").write_text(app.save_screenshot(), encoding="utf-8")
        # run a small demo run to get report
        await pilot.press("ctrl+r")
        await pilot.pause()
        await pilot.pause()
        # switch to report
        app.switch_screen("report")
        if app.last_run_dir:
            app._refresh_report(app.last_run_dir)
        await pilot.pause()
        (out / "ui_report.svg").write_text(app.save_screenshot(), encoding="utf-8")
    print("wrote docs/design/ui_landing.svg and docs/design/ui_report.svg")


if __name__ == "__main__":
    asyncio.run(main())
