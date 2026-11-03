"""Local operator report over bounded JSON span logs; never a public endpoint."""

import argparse
import json
import math
import statistics
import sys
import uuid
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.telemetry import SPAN_NAMES, safe_attributes


def report(lines: Iterable[str], run_id: uuid.UUID | None = None) -> dict[str, Any]:
    records: deque[dict[str, Any]] = deque(maxlen=50_000)
    ignored = 0
    for line in lines:
        if len(line) > 16_384:
            ignored += 1
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("event") != "travel.span":
                ignored += 1
                continue
            duration = row.get("duration_ms")
            if not isinstance(duration, (int, float)) or isinstance(duration, bool):
                ignored += 1
                continue
            if (
                row.get("name") not in SPAN_NAMES
                or type(duration) not in {int, float}
                or (not math.isfinite(duration) or duration < 0)
                or not isinstance(row.get("attributes"), dict)
            ):
                ignored += 1
                continue
            attrs = safe_attributes(row["attributes"])
            if run_id is not None and attrs.get("run_id") != str(run_id):
                continue
            row = {
                "name": row["name"],
                "duration_ms": duration,
                "error": row.get("error") is True,
                "attributes": attrs,
                "trace_id": str(row.get("trace_id", ""))[:32],
            }
            records.append(row)
        except (ValueError, TypeError):
            ignored += 1
    durations: dict[str, list[float]] = defaultdict(list)
    errors: Counter[str] = Counter()
    cache: Counter[str] = Counter()
    usage: Counter[str] = Counter()
    settlements: Counter[str] = Counter()
    for row in records:
        name, attrs = row["name"], row["attributes"]
        durations[name].append(row["duration_ms"])
        if row["error"]:
            errors[name + ":" + attrs.get("code", "UNEXPECTED_ERROR")] += 1
        if name == "retrieval.encode":
            cache[attrs.get("cache_status", "unavailable")] += 1
        elif name == "model.choose":
            usage["calls"] += 1
            usage[
                "reported_calls" if attrs.get("usage_status") == "reported" else "unknown_calls"
            ] += 1
            for key in (
                "input_upper_bound",
                "output_upper_bound",
                "reported_input_tokens",
                "reported_output_tokens",
            ):
                usage[key] += attrs.get(key, 0)
        elif name == "budget.settle":
            settlements[attrs.get("accounting_status", "unavailable") + "_calls"] += 1
            settlements["settled_cost_micro"] += attrs.get("settled_cost_micro", 0)
    operations = {}
    for name, values in sorted(durations.items()):
        operations[name] = dict(
            count=len(values),
            median_ms=statistics.median(values),
            p95_ms=sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)],
            errors=sum(v for k, v in errors.items() if k.startswith(name + ":")),
        )
    return dict(
        version=1,
        spans=len(records),
        max_spans=50_000,
        ignored_lines=ignored,
        trace_count=len({r["trace_id"] for r in records}),
        operations=operations,
        errors=dict(errors),
        embedding_cache=dict(cache),
        model_usage=dict(usage),
        settlements=dict(settlements),
        note="Inclusive sampled-span timings; missing spans/usage are not zero-cost evidence.",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Omit to read stdin")
    parser.add_argument("--run", type=uuid.UUID, help="Filter an owned diagnostic run")
    args = parser.parse_args()
    if args.input:
        if args.input.stat().st_size > 32 * 1024 * 1024:
            parser.error("Use a log slice no larger than 32 MiB")
        with args.input.open(encoding="utf-8") as lines:
            result = report(lines, args.run)
    else:
        result = report(sys.stdin, args.run)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
