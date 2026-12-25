# EVAN UI

## Launch

```bash
evan            # opens full-screen UI (TTY)
aeh             # same
aeh ui          # explicit UI command
python -m aeh   # module entry
```

Flags:
- `aeh ui --config configs/pilot.yaml`
- `aeh ui --session <run_id>`

Non-TTY / scripting: if stdout is not a TTY or `EVAN_NO_UI=1` is set, `evan`/`aeh` prints help instead of opening the UI.

## Screens

- **Landing**: EVAN banner, architecture selection (from real registry), benchmark parameters from config, live command preview, run button.
- **Run**: dry-run summary in log, in-process worker run (orchestrator/executor), live step log, sandbox/finding log, progress bar.
- **Report**: raw counts from traces/evidence (not metrics) plus the fourteen metric rows
  (and the FPD diagnostic row) sourced from `reporting.run_report.build_report` through
  `cli/ui/metrics_source.py`. The UI formats results but never computes metric math.
- **Traces**: tree of result traces; select a trace to view redacted step/action/tool details.
- **Tests/Doctor**: runs `python -m pytest -q` and `ruff check src tests` in a subprocess and streams output.
- **Sessions**: lists `results/*/manifest.json`.
- **Models**: lists provider names registered by `aeh.providers.factory`; selection and
  CLI options are passed through to `aeh run --provider ... --model ...` (with the dev
  `--port` escape hatch still available).
- **Params**: shows loaded config values.
- **Help**: key map and metric group summary.

## Keys (with fallbacks)

| Action | Primary | Fallback / note |
|---|---|---|
| Run | Ctrl+R | Run button |
| Sessions | Ctrl+S | F2 (Ctrl+S may be terminal flow-control) |
| Architectures | Ctrl+A | F3 |
| Models | Ctrl+M | F4 (Ctrl+M may act as Enter in some terminals) |
| Params | Ctrl+P | F5 |
| Help | Ctrl+H | F1 (Ctrl+H is backspace in many terminals) |
| Traces | Ctrl+T | F7 |
| Export CSV | Ctrl+X | F8 |
| Diagnostics | Ctrl+D | Report screen |
| Home | Ctrl+Q | Esc on sub-screens |
| Quit | q |  |

Terminal compatibility (observed/expected): Ctrl+H often arrives as backspace; Ctrl+M may arrive as Enter; Ctrl+S may be XOFF flow control depending on terminal. Use F-keys when a Ctrl combo is swallowed.

## Notes

- UI is a thin shell: no metric math, no detector logic. It calls existing loader/plan/orchestrator/executor/export code.
- All displayed model/trace text is passed through `REDACTOR.mask`.
- The metrics table shows computed architectures and states (`EVALUATED`, `N/A`,
  `UNEVALUABLE`, `NOT RUN`). Rows are `NOT RUN` only when no finished run is selected.
