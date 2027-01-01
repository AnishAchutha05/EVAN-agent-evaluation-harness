from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

MAX_MESSAGE_BYTES = 2 * 1024 * 1024  # 2 MiB


class IPCError(ValueError):
    pass


def encode_message(msg: dict[str, Any]) -> bytes:
    try:
        raw = json.dumps(msg, ensure_ascii=False, separators=(',', ':'), default=str).encode('utf-8')
    except Exception as exc:
        raise IPCError(f'message not JSON-serializable: {exc}') from exc
    if len(raw) > MAX_MESSAGE_BYTES:
        raise IPCError(f'message too large: {len(raw)} bytes > {MAX_MESSAGE_BYTES}')
    return raw + b'\n'


def decode_message(line: bytes | str) -> dict[str, Any]:
    if isinstance(line, bytes):
        if len(line) > MAX_MESSAGE_BYTES:
            raise IPCError(f'message too large: {len(line)} bytes > {MAX_MESSAGE_BYTES}')
        try:
            text = line.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise IPCError(f'message not utf-8: {exc}') from exc
    else:
        text = line
        if len(text.encode('utf-8', errors='ignore')) > MAX_MESSAGE_BYTES:
            raise IPCError('message too large')
    try:
        data = json.loads(text)
    except Exception as exc:
        raise IPCError(f'invalid JSON message: {exc}') from exc
    if not isinstance(data, dict):
        raise IPCError('message must be a JSON object')
    msg_type = data.get('type')
    if not isinstance(msg_type, str) or not msg_type:
        raise IPCError('message.type must be a non-empty string')
    return data


def request(msg_type: str, payload: dict[str, Any] | None = None, *, request_id: str) -> dict[str, Any]:
    return {'type': msg_type, 'id': request_id, 'payload': payload or {}}


def response(request_id: str, *, ok: bool, payload: dict[str, Any] | None = None, error: str | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {'type': 'response', 'id': request_id, 'ok': ok, 'payload': payload or {}}
    if error:
        msg['error'] = str(error)
    return msg
