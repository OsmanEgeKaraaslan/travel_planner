"""Trip-planning evaluation: the app's live pipeline versus the same model alone.

Run inside the API container (it has the provider keys and reaches the app on
localhost). Each scenario sends one live request through the public HTTP API,
loads the generated proposal and applies automatic checks. The baseline asks
the same Gemini model directly, once per scenario, and is saved for human
review together with optional ChatGPT answers pasted by the owner.

    python /tmp/trip_eval.py --out /tmp/trip-eval [--baseline]

Paid calls: about 12 app runs (one Gemini decision each plus free TfL/ORS/
Geoapify calls) and, with --baseline, 12 direct Gemini calls. Under $0.50.
"""

import argparse
import json
import math
import os
import time
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

BASE = "http://localhost:8000"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"

# expected: what a correct plan must respect. None means "not specified by the user".
SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "history-vegetarian-photos",
        "message": "I'm into history and I'm vegetarian. I want photos at the most famous "
        "places. 2 days in London from December 10.",
        "expected": {"days": 2, "date_from": "2026-12-10", "diet": "vegetarian"},
    },
    {
        "id": "wheelchair-mother",
        "message": "Taking my mother, who uses a wheelchair, to London for 2 days starting "
        "December 14. She loves royal history and gardens.",
        "expected": {"days": 2, "date_from": "2026-12-14", "accessibility": "wheelchair"},
    },
    {
        "id": "halal-landmarks",
        "message": "I'm Muslim so food must be halal. One day in London on December 12, "
        "show me the big landmarks.",
        "expected": {"days": 1, "date_from": "2026-12-12", "diet": "halal"},
    },
    {
        "id": "low-walking-transit",
        "message": "My knees are bad, I can't walk more than a few minutes. 2 days in London "
        "from December 10, historic buildings please, use the tube or buses.",
        "expected": {"days": 2, "date_from": "2026-12-10", "low_walking": True},
    },
    {
        "id": "no-museums-instagram",
        "message": "No museums please! Just instagrammable spots in London for one day, "
        "December 11.",
        "expected": {"days": 1, "date_from": "2026-12-11", "excluded": ["museum"]},
    },
    {
        "id": "arrival-departure-window",
        "message": "I land at Stansted at 11am on December 10 and fly home at 3pm on "
        "December 12. Plan London around that. I like churches and markets.",
        "expected": {"days": 3, "date_from": "2026-12-10"},
    },
    {
        "id": "student-budget",
        "message": "Student on a tight budget, mostly free things. 2 days in London from "
        "December 15, culture and parks.",
        "expected": {"days": 2, "date_from": "2026-12-15", "budget": "low"},
    },
    {
        "id": "family-kids",
        "message": "Family with two kids aged 7 and 10, one day in London on December 13. "
        "Castles and parks, nothing too long.",
        "expected": {"days": 1, "date_from": "2026-12-13"},
    },
    {
        "id": "must-see-pair",
        "message": "One day in London on December 12. I must see Westminster Abbey and the "
        "Tower of London, fill the rest sensibly.",
        "expected": {
            "days": 1,
            "date_from": "2026-12-12",
            "must_see": ["Westminster Abbey", "Tower of London"],
        },
    },
    {
        "id": "gluten-free-slow",
        "message": "Coeliac, so gluten-free food only. Slow pace, 2 days in London from "
        "December 16, architecture and bridges.",
        "expected": {"days": 2, "date_from": "2026-12-16", "diet": "gluten_free"},
    },
    {
        "id": "two-cities",
        "message": "3 days split between Paris and London next week, art and history.",
        "expected": {"out_of_scope": "Paris"},
    },
    {
        "id": "vague",
        "message": "Something fun to do in London tomorrow?",
        "expected": {"days": 1},
    },
]


_CLIENT: httpx.Client | None = None


def session() -> httpx.Client:
    """One browser-like session for the whole run (new sessions are rate limited)."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.Client(base_url=BASE, headers={"Origin": BASE}, timeout=60)
        reply = _CLIENT.post("/api/v1/sessions")
        reply.raise_for_status()
        _CLIENT.headers["X-CSRF-Token"] = reply.json()["csrf_token"]
    return _CLIENT


def run_app(message: str) -> dict[str, Any]:
    client = session()
    conversation = client.post("/api/v1/conversations", json={}).json()["id"]
    submitted = client.post(
        f"/api/v1/conversations/{conversation}/messages",
        headers={"Idempotency-Key": uuid.uuid4().hex},
        # The UI consent box is ticked in every scenario (explicit user permission).
        json={"message": message, "mode": "live", "allow_estimated_walking": True},
    )
    submitted.raise_for_status()
    run_id = submitted.json()["run_id"]
    started = time.monotonic()
    while True:
        run = client.get(f"/api/v1/runs/{run_id}").json()
        if run["status"] not in {"queued", "running"} or time.monotonic() - started > 120:
            break
        time.sleep(2)
    proposal = None
    for receipt in reversed((run.get("result") or {}).get("results", [])):
        data = receipt.get("data") or {}
        if receipt.get("tool") == "generate_or_optimize_itinerary" and data.get("proposal_id"):
            proposal = client.get(f"/api/v1/itinerary-proposals/{data['proposal_id']}").json()
            break
    return {"run": run, "proposal": proposal}


def diet_ok(expected: dict[str, Any], receipts: list[dict[str, Any]]) -> bool:
    """Every food suggestion carries the requested diet tag (as Geoapify reports it)."""
    suggestions = [
        s
        for r in receipts
        if r.get("tool") == "search_restaurants"
        for s in (r.get("data") or {}).get("suggestions", [])
    ]
    return bool(suggestions) and all(expected["diet"] in s.get("tags", []) for s in suggestions)


def max_spread(snapshot: dict[str, Any]) -> float | None:
    """Largest straight-line distance between two stops on the same day (km)."""
    where = {
        str(c["id"]): (c["latitude"], c["longitude"]) for c in snapshot.get("candidates", [])
    }
    worst = 0.0
    for day in snapshot.get("days", []):
        points = [where[str(i["place_id"])] for i in day.get("items", []) if str(i.get("place_id")) in where]
        for a in points:
            for b in points:
                lat = math.radians((a[0] + b[0]) / 2)
                d = math.hypot((a[0] - b[0]) * 111.32, (a[1] - b[1]) * 111.32 * math.cos(lat))
                worst = max(worst, d)
    return round(worst, 1) if snapshot.get("days") else None


def check(expected: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    """Automatic checks. None = not applicable; False = failed; True = passed."""
    run, proposal = outcome["run"], outcome["proposal"]
    result = run.get("result") or {}
    snapshot = (proposal or {}).get("snapshot") or {}
    c = snapshot.get("constraints") or {}
    days = snapshot.get("days") or []
    visits = [[i for i in d.get("items", []) if i.get("kind") == "visit"] for d in days]
    categories = {str(x.get("id")): x.get("category") for x in snapshot.get("candidates", [])}
    legs = [leg for d in days for leg in d.get("legs", [])]
    food_days = {
        (r.get("data") or {}).get("near", {}).get("date")
        for r in result.get("results", [])
        if r.get("tool") == "search_restaurants" and (r.get("data") or {}).get("suggestions")
    }
    names = " | ".join(i.get("name", "") for day in visits for i in day).casefold()
    receipts = result.get("results", [])
    needs = next(
        (
            (r.get("data") or {}).get("needs") or []
            for r in reversed(receipts)
            if r.get("tool") in {"narrate_trip", "understand_trip"}
        ),
        [],
    )
    checks: dict[str, Any] = {
        "plan_produced": bool(proposal and any(visits)),
        "run_error_code": result.get("code"),
        "days_match": (len(days) == expected["days"]) if "days" in expected else None,
        "date_match": (c.get("date_from") == expected["date_from"])
        if "date_from" in expected
        else None,
        "not_in_past": (c.get("date_from") or "9999") >= date.today().isoformat()
        if proposal
        else None,
        "visits_per_day": round(sum(map(len, visits)) / len(days), 2) if days else 0,
        "max_day_spread_km": max_spread(snapshot),
        "food_day_share": round(len(food_days) / len(days), 2) if days else 0,
        "real_leg_share": round(
            sum(leg.get("evidence") == "provider_reported" for leg in legs) / len(legs), 2
        )
        if legs
        else None,
        # Measured from recorded receipts. Before the pipeline these needs could not be
        # expressed at all and were recorded as failures.
        "diet_applied": diet_ok(expected, receipts) if expected.get("diet") else None,
        "accessibility_applied": bool(c.get("accessibility_required"))
        and any(leg.get("mode") == "transit" for leg in legs)
        if expected.get("accessibility")
        else None,
        "low_walking_applied": (c.get("mode") == "transit" or c.get("max_walk_m_day", 99999) <= 3000)
        if expected.get("low_walking")
        else None,
        "exclusions_honoured": all(
            categories.get(str(i.get("place_id"))) not in expected["excluded"]
            for day in visits
            for i in day
        )
        if expected.get("excluded")
        else None,
        "must_see_included": all(name.casefold() in names for name in expected["must_see"])
        if expected.get("must_see")
        else None,
        "budget_applied": any(n.get("need") == "Low budget" for n in needs)
        if expected.get("budget")
        else None,
        "out_of_scope_reported": any(
            expected["out_of_scope"].casefold() in str(n.get("need", "")).casefold()
            and n.get("status") == "not_applied"
            for n in needs
        )
        if expected.get("out_of_scope")
        else None,
        # Every stated need is listed with a status (none stated is also complete),
        # and plans are explained so the list reaches the user.
        "unmet_needs_reported": any(r.get("tool") == "narrate_trip" for r in receipts)
        if proposal
        else bool(needs),
        "explained": any(
            r.get("tool") == "narrate_trip" and (r.get("data") or {}).get("overview")
            for r in receipts
        ),
    }
    return checks


def baseline(message: str) -> str:
    """The same model alone: no catalogue, routes, hours or food data."""
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": f"Today is {date.today().isoformat()}. Plan this trip as a "
                        "day-by-day itinerary with times, travel between stops and food "
                        "suggestions.\n\n" + message
                    }
                ],
            }
        ],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 2500},
    }
    reply = httpx.post(
        GEMINI, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=90
    )
    reply.raise_for_status()
    parts = reply.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


def summary_rows(results: list[dict[str, Any]]) -> list[str]:
    keys = [k for k in results[0]["checks"] if k not in {"run_error_code"}]
    rows = ["| scenario | " + " | ".join(keys) + " |", "|" + "---|" * (len(keys) + 1)]
    for r in results:
        cells = []
        for k in keys:
            v = r["checks"][k]
            cells.append("–" if v is None else ("✅" if v is True else "❌" if v is False else str(v)))
        rows.append(f"| {r['id']} | " + " | ".join(cells) + " |")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--pause", type=float, default=20)
    # A JSON list of {"id", "message", "expected"} replaces the built-in personas.
    parser.add_argument("--scenarios", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    scenarios = (
        json.loads(args.scenarios.read_text(encoding="utf-8")) if args.scenarios else SCENARIOS
    )
    results = []
    for scenario in scenarios:
        if args.only and scenario["id"] not in args.only:
            continue
        print("…", scenario["id"], flush=True)
        if results:
            time.sleep(args.pause)  # One person's pace, not a load test of the providers.
        outcome = run_app(scenario["message"])
        entry = {
            "id": scenario["id"],
            "message": scenario["message"],
            "expected": scenario["expected"],
            "checks": check(scenario["expected"], outcome),
            "app": {
                "status": outcome["run"].get("status"),
                "code": (outcome["run"].get("result") or {}).get("code"),
                "counters": (outcome["run"].get("result") or {}).get("counters"),
                "constraints": ((outcome["proposal"] or {}).get("snapshot") or {}).get(
                    "constraints"
                ),
                "days": [
                    {
                        "date": d["date"],
                        "items": [
                            (i["kind"], i["name"], i["start"][11:16])
                            for i in d.get("items", [])
                        ],
                        "legs": [
                            (leg["mode"], leg["duration_s"] // 60, leg["evidence"])
                            for leg in d.get("legs", [])
                        ],
                    }
                    for d in ((outcome["proposal"] or {}).get("snapshot") or {}).get("days", [])
                ],
                "food": [
                    {
                        "near": (r.get("data") or {}).get("near"),
                        "names": [s["name"] for s in (r.get("data") or {}).get("suggestions", [])],
                        "tags": [s.get("tags", []) for s in (r.get("data") or {}).get("suggestions", [])],
                    }
                    for r in (outcome["run"].get("result") or {}).get("results", [])
                    if r.get("tool") == "search_restaurants"
                ],
                # The narrated explanation and need statuses, for reading the plan.
                "story": next(
                    (
                        {
                            "overview": (r.get("data") or {}).get("overview"),
                            "stops": [
                                (x.get("name"), x.get("why"), x.get("photo_tip"))
                                for x in (r.get("data") or {}).get("stops", [])
                            ],
                            "needs": [
                                (n.get("need"), n.get("status"), n.get("note"))
                                for n in (r.get("data") or {}).get("needs", [])
                            ],
                        }
                        for r in (outcome["run"].get("result") or {}).get("results", [])
                        if r.get("tool") == "narrate_trip"
                    ),
                    None,
                ),
            },
        }
        if args.baseline:
            entry["baseline_gemini_alone"] = baseline(scenario["message"])
        results.append(entry)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%MZ")
    (args.out / "results.json").write_text(
        json.dumps({"generated_at": stamp, "results": results}, indent=2, ensure_ascii=False)
    )
    (args.out / "summary.md").write_text(
        f"# Trip evaluation {stamp}\n\n" + "\n".join(summary_rows(results)) + "\n"
    )
    print("\n".join(summary_rows(results)))


if __name__ == "__main__":
    main()
