# -*- coding: utf-8 -*-
"""Phase-0 schema-token meter (harness-blueprint issue #1).

Counts the serialized ``tools`` block that rides **every model request**
(``QwenPawAgent._call_model`` and the refreshed-input retry path) and
attributes it per source: ``builtin`` vs ``<protocol>:<driver>`` for
Driver/MCP capabilities.  One small JSONL record per request under
``WORKING_DIR/QWENPAW_SCHEMA_METER_FILE`` (default ``schema_meter.jsonl``).

Design notes:
- Hot path only snapshots the request and queues one worker job;
  serialization, tokenization and file IO run on a single background
  thread, so the event loop never blocks on the meter.  The queue is
  bounded; records are dropped (and counted) rather than delaying calls.
- Attribution is name-keyed and first-registration wins; repeated
  conflicting registrations bump ``attribution_collisions`` instead of
  rewriting history.  Entries are bounded by distinct tool names.
- Every entry point swallows its own errors and must never affect the
  model call path.  Kill switch: ``QWENPAW_SCHEMA_METER=0`` (also
  ``false``/``off``/``no``), read live on every request.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..constant import SCHEMA_METER_FILE, WORKING_DIR

logger = logging.getLogger(__name__)

_DISABLE_VALUES = {"0", "false", "off", "no", "disable"}
_MAX_FILE_BYTES = 8 * 1024 * 1024
_MAX_PENDING = 512

_sources_lock = threading.Lock()
_sources: dict[str, str] = {}
_collisions = 0
_dropped_requests = 0
_pending = 0
_pending_lock = threading.Lock()
_executor: Any = None
_executor_lock = threading.Lock()
_tokenizer: Any = None
_tokenizer_state = 0  # 0 = untried, 1 = loaded, 2 = unavailable
_warned_degraded = False
_path_override: Path | None = None  # tests only


def enabled() -> bool:
    """Meter on unless explicitly disabled (Phase-0 default-on)."""
    val = os.environ.get("QWENPAW_SCHEMA_METER", "").strip().lower()
    return val not in _DISABLE_VALUES


def set_meter_path(path: Path | None) -> None:
    """Override the meter file path (unit tests); ``None`` restores."""
    global _path_override
    _path_override = path


def meter_path() -> Path:
    if _path_override is not None:
        return _path_override
    return Path(WORKING_DIR) / SCHEMA_METER_FILE


def register_tool_source(tool_name: str, source: str) -> None:
    """Map a tool name to its origin (e.g. ``mcp:gitmcp``), first-wins."""
    global _collisions
    if not tool_name:
        return
    with _sources_lock:
        existing = _sources.get(tool_name)
        if existing is None:
            _sources[tool_name] = source
        elif existing != source:
            _collisions += 1


def _get_executor() -> Any:
    global _executor
    if _executor is None:
        with _executor_lock:
            if _executor is None:
                from concurrent.futures import ThreadPoolExecutor

                _executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="schema-meter",
                )
    return _executor


def _agent_id() -> str:
    try:
        from ..app.agent_context import peek_current_agent_id

        return peek_current_agent_id() or ""
    except Exception:  # pragma: no cover - context may be absent in tests
        return ""


def _get_tokenizer() -> Any:
    """Lazy-load the bundled HF fast tokenizer; None after any failure."""
    global _tokenizer, _tokenizer_state, _warned_degraded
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
    except Exception:
        pass
    if _tokenizer is None and not _warned_degraded:
        _warned_degraded = True
        logger.warning(
            "schema meter: bundled tokenizer unavailable, falling back to "
            "bytes/4 estimates (records will say estimator=bytes/4)",
        )
    return _tokenizer


def _count(text: str) -> tuple[int, str]:
    tok = _get_tokenizer()
    if tok is not None:
        try:
            return len(tok.encode(text, add_special_tokens=False).ids), "hf"
        except Exception:  # pragma: no cover - defensive
            pass
    return int(len(text.encode("utf-8")) / 4 + 0.5), "bytes/4"


def _write_record(
    agent_id: str,
    model_key: str | None,
    tools: list[Any],
    sources: dict[str, str],
) -> None:
    per: dict[str, dict[str, int]] = {}
    methods: set[str] = set()
    total_tools = 0
    dropped_tools = 0
    for tool in tools:
        func = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(func, dict):
            continue
        name = func.get("name") or "?"
        source = sources.get(name, "builtin")
        try:
            blob = json.dumps(tool, sort_keys=True, ensure_ascii=False)
        except Exception:
            try:
                blob = json.dumps(tool, sort_keys=True, default=str)
            except Exception:
                dropped_tools += 1
                continue
        tokens, method = _count(blob)
        methods.add(method)
        total_tools += 1
        entry = per.setdefault(source, {"tools": 0, "bytes": 0, "tokens": 0})
        entry["tools"] += 1
        entry["bytes"] += len(blob.encode("utf-8"))
        entry["tokens"] += tokens
    if not total_tools:
        return
    estimator = (
        methods.pop() if len(methods) == 1 else "mixed" if methods else "?"
    )
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "agent_id": agent_id,
        "model": model_key,
        "estimator": estimator,
        "total_tools": total_tools,
        "total_tokens": sum(e["tokens"] for e in per.values()),
        "sources": per,
    }
    if dropped_tools:
        record["dropped_tools"] = dropped_tools
    with _sources_lock:
        if _collisions:
            record["attribution_collisions"] = _collisions
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    path = meter_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except FileNotFoundError:
        pass
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)


def meter_tool_schemas(
    model_key: str | None,
    tools: list[dict] | None,
) -> None:
    """Queue one request's schema measurement. Never raises or blocks."""
    global _dropped_requests, _pending
    if not enabled() or not tools:
        return
    try:
        with _pending_lock:
            if _pending >= _MAX_PENDING:
                _dropped_requests += 1
                return
            _pending += 1
        payload = list(tools)
        with _sources_lock:
            snapshot = dict(_sources)
        agent_id = _agent_id()

        def work() -> None:
            global _pending
            try:
                _write_record(agent_id, model_key, payload, snapshot)
            except Exception:  # pragma: no cover - metering never breaks
                logger.debug("schema meter write failed", exc_info=True)
            finally:
                with _pending_lock:
                    _pending -= 1

        _get_executor().submit(work)
    except Exception:  # pragma: no cover - metering never breaks calls
        logger.debug("schema meter skipped", exc_info=True)


def flush_pending(timeout: float = 5.0) -> None:
    """Block until queued writes finished (tests / shutdown only)."""
    try:
        future = _get_executor().submit(lambda: None)
        future.result(timeout=timeout)
    except Exception:  # pragma: no cover
        pass
