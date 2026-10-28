"""Reproducible bounded planner measurement using explicitly synthetic fixtures."""

import json
import time

from planning_fixtures import candidate, constraints, matrix

from app.planning import generate


def main():
    values = [candidate(i, duration_minutes=30) for i in range(1, 31)]
    routes = matrix(values)
    samples = []
    counts = []
    for _ in range(5):
        start = time.perf_counter()
        result = generate(constraints(days=5), values, routes)
        samples.append(round(time.perf_counter() - start, 6))
        assert not result.report.hard_violations
        counts.append(sum(i.kind == "visit" for d in result.days for i in d.items))
    assert max(samples) < 5
    print(
        json.dumps(
            {
                "fixture": "synthetic-30-candidates-5-days",
                "samples_s": samples,
                "max_s": max(samples),
                "visit_counts": counts,
                "external_calls": 0,
                "global_optimality_claimed": False,
            }
        )
    )


if __name__ == "__main__":
    main()
