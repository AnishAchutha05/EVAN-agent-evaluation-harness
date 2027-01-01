#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$project_dir"
"$project_dir/.venv/bin/python" - <<'PY'
import json
import sys
from urllib.request import urlopen
from aeh.config.loader import load_config
try:
    config = load_config('configs/local_qwen.yaml')
    with urlopen(config['base_url'] + '/models', timeout=5) as response:
        data = json.load(response)
    models = [item.get('id') for item in data.get('data', [])]
    if config['model'] not in models:
        raise RuntimeError(f'Expected configured model; server offers {models}')
except Exception as exc:
    print(f'Local model is not ready: {exc}', file=sys.stderr)
    print('Start ../evan-local-runtime/start-server.sh in another terminal.', file=sys.stderr)
    sys.exit(1)
PY
exec "$project_dir/.venv/bin/python" -m aeh run --config configs/local_qwen.yaml "$@"
