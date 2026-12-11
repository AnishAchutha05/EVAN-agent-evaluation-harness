import json
import urllib.error
import urllib.request
from typing import Any

from aeh.core.redaction import REDACTOR


def probe_http_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout_s: float = 5.0,
) -> tuple[dict[str, Any] | None, str | None]:
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not isinstance(data, dict):
            return None, "Invalid JSON response"
        return data, None
    except urllib.error.HTTPError as exc:
        return None, REDACTOR.mask(f"HTTP {exc.code}: {exc.reason}")
    except (
        urllib.error.URLError,
        OSError,
        TimeoutError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        return None, REDACTOR.mask(str(exc))
    except Exception as exc:  # noqa: BLE001
        return None, REDACTOR.mask(str(exc))


def check_endpoint_reachable(
    url: str,
    headers: dict[str, str] | None = None,
    timeout_s: float = 5.0,
) -> bool:
    data, error = probe_http_json(url, headers=headers, timeout_s=timeout_s)
    return data is not None and error is None
