#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize the schema meter (harness-blueprint issue #1 baseline).

Usage: python scripts/schema_report.py [path/to/schema_meter.jsonl]
Default path: ``WORKING_DIR / QWENPAW_SCHEMA_METER_FILE``.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from qwenpaw.constant import SCHEMA_METER_FILE, WORKING_DIR


def _load(path: Path) -> list[dict]:
    records = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                print(f"warning: skipped torn line ({len(records)} usable)",
                      file=sys.stderr)
    return records


def _median(sorted_vals: list[int]) -> float:
    n = len(sorted_vals)
    mid = n // 2
    if n % 2:
        return float(sorted_vals[mid])
    return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path(WORKING_DIR) / SCHEMA_METER_FILE
    )
    if not path.exists():
        print(f"no meter file at {path} (deploy the meter, then re-run)")
        sys.exit(1)

    records = _load(path)
    if not records:
        print(f"empty meter file: {path}")
        sys.exit(1)

    per_source = defaultdict(lambda: {"tools": 0, "tokens": 0})
    totals = []
    agents: dict[str, int] = defaultdict(int)
    estimators = set()
    for rec in records:
        totals.append(rec.get("total_tokens", 0))
        agents[rec.get("agent_id") or "?"] += 1
        estimators.add(rec.get("estimator", "?"))
        for src, ent in rec.get("sources", {}).items():
            per_source[src]["tools"] += ent["tools"]
            per_source[src]["tokens"] += ent["tokens"]

    totals.sort()
    n = len(records)
    print(f"file: {path}")
    print(f"requests metered: {n}  estimators: {sorted(estimators)}")
    print(f"schema tokens/request: avg={sum(totals)/n:.0f} "
          f"median={_median(totals):.0f} max={totals[-1]}")
    print("\nper source (avg tokens/request, avg tools/request):")
    for src, ent in sorted(
        per_source.items(), key=lambda kv: -kv[1]["tokens"] / n
    ):
        print(f"  {src:<28} {ent['tokens']/n:8.0f} tok  "
              f"{ent['tools']/n:5.1f} tools")
    print("\nper agent:", dict(agents))


if __name__ == "__main__":
    main()
