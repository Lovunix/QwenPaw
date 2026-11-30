#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize schema_meter.jsonl (harness-blueprint issue #1 baseline).

Usage: python scripts/schema_report.py [path/to/schema_meter.jsonl]
Default path: $QWENPAW_WORKING_DIR/schema_meter.jsonl (~/.qwenpaw by default).
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path


def main() -> None:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        base = os.environ.get("QWENPAW_WORKING_DIR", "~/.qwenpaw")
        path = Path(base).expanduser() / "schema_meter.jsonl"
    if not path.exists():
        print(f"no meter file at {path} (deploy the meter, then re-run)")
        sys.exit(1)

    requests = 0
    per_source = defaultdict(lambda: {"tools": 0, "tokens": 0})
    totals = []
    agents = defaultdict(int)
    estimator = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        requests += 1
        agents[rec.get("agent", "?")] += 1
        estimator = rec.get("estimator", estimator)
        totals.append(rec.get("total_tokens", 0))
        for src, ent in rec.get("sources", {}).items():
            per_source[src]["tools"] += ent["tools"]
            per_source[src]["tokens"] += ent["tokens"]

    if not requests:
        print(f"empty meter file: {path}")
        sys.exit(1)

    totals.sort()
    print(f"file: {path}")
    print(f"requests metered: {requests}  estimator: {estimator}")
    print(f"schema tokens/request: avg={sum(totals)/len(totals):.0f} "
          f"median={totals[len(totals)//2]} max={totals[-1]}")
    print("\nper source (avg tokens/request, tool count per request):")
    for src, ent in sorted(
        per_source.items(), key=lambda kv: -kv[1]["tokens"] / requests
    ):
        avg_tok = ent["tokens"] / requests
        avg_tools = ent["tools"] / requests
        print(f"  {src:<28} {avg_tok:8.0f} tok  {avg_tools:5.1f} tools")
    print("\nper agent:", dict(agents))


if __name__ == "__main__":
    main()
