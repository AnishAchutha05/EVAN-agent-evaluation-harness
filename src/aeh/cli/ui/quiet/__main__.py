"""Private launcher for Quiet Bench; does not change the default TUI entry point."""

from __future__ import annotations

import argparse
import sys

from aeh.cli.ui.quiet.app import QuietBenchApp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m aeh.cli.ui.quiet",
        description="Launch the Quiet Bench M1 read-only inspection TUI.",
    )
    parser.add_argument(
        "--results-root",
        default="results",
        help="Run artifacts directory to inspect read-only (default: results)",
    )
    args = parser.parse_args(argv)
    QuietBenchApp(results_root=args.results_root).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
