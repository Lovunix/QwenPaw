# -*- coding: utf-8 -*-
"""Phase-0 schema-token meter (harness-blueprint issue #1).

Counts the serialized ``tools`` block that rides **every model request**
(``QwenPawAgent._call_model``) and attributes it per source:
``builtin`` vs ``<protocol>:<driver>`` for Driver/MCP capabilities.
Output is one small JSONL line per request under
``WORKING_DIR/schema_meter.jsonl`` (override: ``QWENPAW_SCHEMA_METER_FILE``).

Purely observational — every entry point swallows its own errors and must
never affect the model call path.  Kill switch: ``QWENPAW_SCHEMA_METER=0``.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from ..constant import WORKING_DIR

logger = logging.getLogger(__name__)

METER_FILENAME = "schema_meter.jsonl"

_lock = threading.Lock()
_sources: dict[str, str] = {}
_enabled: bool | None = None
_tokenizer: Any = None
_tokenizer_state = 0  # 0 = untried, 1 = loaded, 2 = unavailable


def enabled() -> bool:
    """Meter on unless explicitly disabled (Phase-0 default-on)."""
    global _enabled
    if _enabled is None:
        val = os.environ.get("QWENPAW_SCHEMA_METER", "").strip().lower()
        _enabled = val not in ("0", "false", "off")
    return _enabled


def meter_file() -> Path:
    override = os.environ.get("QWENPAW_SCHEMA_METER_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path(WORKING_DIR) / METER_FILENAME


def register_tool_source(tool_name: str, source: str) -> None:
    """Map a tool name to its origin (e.g. ``mcp:gitmcp``)."""
    if not tool_name:
        return
    with _lock:
        _sources[tool_name] = source


def _get_tokenizer() -> Any:
    """Lazy-load the bundled HF fast tokenizer; None after any failure."""
    global _tokenizer, _tokenizer_state
    if _tokenizer_state != 0:
        return _tokenizer
    _tokenizer_state = 2
    try:
        from tokenizers import Tokenizer

        path = (
            Path(__file__).resolve().parent.parent
            / "tokenizer"
            / "tokenizer.json"
        )
        if path.exists():
            _tokenizer = Tokenizer.from_file(str(path))
            _tokenizer_state = 1
    except Exception:  # pragma: no cover - optional dependency
        logger.debug("schema meter: tokenizer unavailable, using bytes/4")
    return _tokenizer


def _count(text: str) -> tuple[int, str]:
    tok = _get_tokenizer()
    if tok is not None:
        try:
            return len(tok.encode(text, add_special_tokens=False).ids), "hf"
        except Exception:  # pragma: no cover - defensive
            pass
    return int(len(text.encode("utf-8")) / 4 + 0.5), "bytes/4"


def meter_tool_schemas(
    agent_id: str,
    model_key: str | None,
    tools: list[dict] | None,
) -> None:
    """Record one request's tool-schema cost. Never raises."""
    if not enabled() or not tools:
        return
    try:
        per: dict[str, dict[str, int]] = {}
        method = "bytes/4"
        total_tools = 0
        for tool in tools:
            func = tool.get("function") if isinstance(tool, dict) else None
            if not isinstance(func, dict):
                continue
            name = func.get("name") or "?"
            with _lock:
                source = _sources.get(name, "builtin")
            blob = json.dumps(tool, sort_keys=True, ensure_ascii=False)
            tokens, method = _count(blob)
            total_tools += 1
            entry = per.setdefault(
                source,
                {"tools": 0, "bytes": 0, "tokens": 0},
            )
            entry["tools"] += 1
            entry["bytes"] += len(blob.encode("utf-8"))
            entry["tokens"] += tokens
        if not total_tools:
            return
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "agent": agent_id,
            "model": model_key,
            "estimator": method,
            "total_tools": total_tools,
            "total_tokens": sum(e["tokens"] for e in per.values()),
            "sources": per,
        }
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        path = meter_file()
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:  # pragma: no cover - metering must never break calls
        logger.debug("schema meter skipped", exc_info=True)
