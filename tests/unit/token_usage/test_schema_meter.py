# -*- coding: utf-8 -*-
"""Unit tests for the Phase-0 schema-token meter (harness-blueprint #1)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from qwenpaw.token_usage import schema_meter as m

_TOOLS = [
    {
        "function": {
            "name": "search_code",
            "description": "Search code in GitHub repos",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "function": {
            "name": "read_file",
            "description": "Read a file",
            "parameters": {"type": "object"},
        },
    },
]


def _meter_in(tmp_dir: str) -> Path:
    path = Path(tmp_dir) / "meter.jsonl"
    m.set_meter_path(path)
    return path


def _records(path: Path) -> list[dict]:
    assert path.exists(), "meter file missing"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln]
    return [json.loads(ln) for ln in lines]


def test_meter_writes_attributed_record() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    m.register_tool_source("search_code", "mcp:gitmcp")
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            m.meter_tool_schemas("model-y", [*_TOOLS, {"not-a-tool": True}])
            m.flush_pending()
            records = _records(path)
            assert len(records) == 1, records
            rec = records[0]
            assert rec["total_tools"] == 2
            assert rec["sources"]["mcp:gitmcp"]["tools"] == 1
            assert rec["sources"]["builtin"]["tools"] == 1
            assert rec["total_tokens"] > 0
            assert rec["estimator"] in ("hf", "bytes/4", "mixed")
            assert rec["ts"].endswith("+00:00")
        finally:
            m.set_meter_path(None)


def test_first_wins_attribution_and_collisions_counted() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    m.register_tool_source("dup_tool", "mcp:first")
    m.register_tool_source("dup_tool", "mcp:second")
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            m.meter_tool_schemas(
                "m",
                [{"function": {"name": "dup_tool", "parameters": {}}}],
            )
            m.flush_pending()
            rec = _records(path)[0]
            assert "mcp:first" in rec["sources"]
            assert rec.get("attribution_collisions", 0) >= 1
        finally:
            m.set_meter_path(None)


def test_kill_switch_live_and_reversible() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            os.environ["QWENPAW_SCHEMA_METER"] = "no"
            assert not m.enabled()
            m.meter_tool_schemas("m", _TOOLS)
            m.flush_pending()
            assert not path.exists()
            os.environ["QWENPAW_SCHEMA_METER"] = "1"
            assert m.enabled()
            m.meter_tool_schemas("m", _TOOLS)
            m.flush_pending()
            assert path.exists()
        finally:
            os.environ.pop("QWENPAW_SCHEMA_METER", None)
            m.set_meter_path(None)


def test_non_serializable_tool_counted_not_dropping_record() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            m.meter_tool_schemas(
                "m",
                [
                    {"function": {"name": "weird", "parameters": {"x": b"bytes"}}},
                    *_TOOLS,
                ],
            )
            m.flush_pending()
            rec = _records(path)[0]
            # bytes is JSON-serializable via default=str, so nothing is lost
            assert rec["total_tools"] == 3
        finally:
            m.set_meter_path(None)


def test_bad_input_never_raises_or_writes() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            for bad in (None, [], ["garbage", 42]):
                m.meter_tool_schemas("m", bad)
            m.flush_pending()
            assert not path.exists()
        finally:
            m.set_meter_path(None)


def test_rotation_bounds_file_size() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = _meter_in(tmp)
        try:
            path.write_text("x" * (9 * 1024 * 1024), encoding="utf-8")
            m.meter_tool_schemas("m", _TOOLS)
            m.flush_pending()
            assert path.exists()
            assert path.stat().st_size < 1024 * 1024
            assert Path(str(path) + ".1").exists()
        finally:
            m.set_meter_path(None)


if __name__ == "__main__":
    test_meter_writes_attributed_record()
    test_first_wins_attribution_and_collisions_counted()
    test_kill_switch_live_and_reversible()
    test_non_serializable_tool_counted_not_dropping_record()
    test_bad_input_never_raises_or_writes()
    test_rotation_bounds_file_size()
    m.flush_pending()
    print("schema_meter: all tests passed")
