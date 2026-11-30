# -*- coding: utf-8 -*-
"""Unit tests for the Phase-0 schema-token meter (harness-blueprint #1)."""
from __future__ import annotations

import importlib
import json
import os
import tempfile
from pathlib import Path


def _fresh_meter(tmp_file: str) -> object:
    os.environ["QWENPAW_SCHEMA_METER_FILE"] = tmp_file
    from qwenpaw.token_usage import schema_meter

    return importlib.reload(schema_meter)


def test_meter_writes_attributed_record() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "meter.jsonl")
        meter = _fresh_meter(path)
        meter.register_tool_source("search_code", "mcp:gitmcp")
        tools = [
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
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {"not-a-tool": True},  # malformed entry must be skipped
        ]
        meter.meter_tool_schemas("agent-x", "model-y", tools)

        lines = Path(path).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1, lines
        record = json.loads(lines[0])
        assert record["total_tools"] == 2
        assert record["sources"]["mcp:gitmcp"]["tools"] == 1
        assert record["sources"]["builtin"]["tools"] == 1
        assert record["total_tokens"] > 0
        for entry in record["sources"].values():
            assert entry["tokens"] > 0 and entry["bytes"] > 0
        assert record["estimator"] in ("hf", "bytes/4")


def test_kill_switch_disables_meter() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "meter.jsonl")
        os.environ["QWENPAW_SCHEMA_METER"] = "0"
        try:
            meter = _fresh_meter(path)
            del meter  # reload clears cache, then enabled() re-reads env
            from qwenpaw.token_usage import schema_meter as m2

            m2.meter_tool_schemas(
                "a",
                "m",
                [{"function": {"name": "t", "parameters": {}}}],
            )
        finally:
            os.environ.pop("QWENPAW_SCHEMA_METER", None)
        assert not Path(path).exists()


def test_meter_never_raises_on_bad_input() -> None:
    os.environ.pop("QWENPAW_SCHEMA_METER", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "meter.jsonl")
        meter = _fresh_meter(path)
        meter.meter_tool_schemas("a", "m", None)
        meter.meter_tool_schemas("a", "m", [])
        meter.meter_tool_schemas("a", "m", ["garbage", 42])
        assert not Path(path).exists()


if __name__ == "__main__":
    test_meter_writes_attributed_record()
    test_kill_switch_disables_meter()
    test_meter_never_raises_on_bad_input()
    print("schema_meter: all tests passed")
