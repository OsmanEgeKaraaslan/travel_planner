import { useState } from "react";
import type { FormEvent } from "react";
import type { Generate } from "./types";
import { Icon } from "./Icon";

export function PlanForm({
  city,
  query,
  busy,
  onSubmit,
}: {
  city: string | null;
  query: string;
  busy: boolean;
  onSubmit: (body: Generate) => void;
}) {
  const nextWeek = new Date();
  nextWeek.setDate(nextWeek.getDate() + 7);
  const [date, setDate] = useState(nextWeek.toLocaleDateString("en-CA"));
  const [days, setDays] = useState(2);
  const [pace, setPace] = useState<"slow" | "normal" | "fast">("normal");
  const [walk, setWalk] = useState(8);
  const [leg, setLeg] = useState(2);
  const [budget, setBudget] = useState("");
  const [adults, setAdults] = useState(1);
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("18:00");
  const [estimates, setEstimates] = useState(false);
  const [checked, setChecked] = useState(false);
  const [verifiedBudget, setVerifiedBudget] = useState(false);
  const [accessibility, setAccessibility] = useState(false);
  const [meal, setMeal] = useState(true);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [error, setError] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!city) {
      setError("London catalogue unavailable. Reconnect before planning.");
      return;
    }
    if (start >= end) {
      setError("The daily end time must be later than the start time.");
      return;
    }
    if (budget && (!Number.isFinite(Number(budget)) || Number(budget) < 0)) {
      setError("Enter a nonnegative budget in GBP.");
      return;
    }
    setError("");
    onSubmit({
      query: query.trim() || "cultural history",
      keep_order: false,
      constraints: {
        destination_id: city,
        date_from: date,
        days,
        pace,
        adults,
        mode: "walk",
        timezone: "Europe/London",
        meal_minutes: 45,
        daily_window: { start, end },
        max_walk_m_day: Math.round(walk * 1000),
        max_walk_m_leg: Math.round(leg * 1000),
        allow_estimated_walking: estimates,
        require_checked_hours: checked,
        require_verified_budget: verifiedBudget,
        accessibility_required: accessibility,
        currency: "GBP",
        budget_pence: budget ? Math.round(Number(budget) * 100) : null,
        meal_window: meal ? { start: "12:30", end: "14:00" } : null,
        excluded_categories: excluded,
      },
    });
  }
  return (
    <form className="plan-form" onSubmit={submit}>
      <p>
        Builds a day-by-day plan from the places in your current search, with
        your own rules and no AI. To have a trip planned from a description,
        turn on live AI and tell the chat about it.
      </p>
      <div className="form-grid">
        <label>
          First day
          <input
            type="date"
            required
            min="2000-01-01"
            max="2100-12-27"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
        <label>
          Days
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {[1, 2, 3, 4, 5].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="form-grid">
        <label>
          Day starts
          <input
            type="time"
            required
            value={start}
            onChange={(e) => setStart(e.target.value)}
          />
        </label>
        <label>
          Day ends
          <input
            type="time"
            required
            value={end}
            onChange={(e) => setEnd(e.target.value)}
          />
        </label>
      </div>
      <div className="form-grid">
        <label>
          Pace
          <select
            value={pace}
            onChange={(e) => setPace(e.target.value as typeof pace)}
          >
            <option value="slow">Unhurried</option>
            <option value="normal">Balanced</option>
            <option value="fast">Brisk</option>
          </select>
        </label>
        <label>
          Adults
          <input
            type="number"
            min="1"
            max="8"
            required
            value={adults}
            onChange={(e) => setAdults(Number(e.target.value))}
          />
        </label>
      </div>
      <div className="form-grid">
        <label>
          Walking / day (km)
          <input
            type="number"
            min="0"
            max="40"
            step="0.5"
            required
            value={walk}
            onChange={(e) => setWalk(Number(e.target.value))}
          />
        </label>
        <label>
          Longest leg (km)
          <input
            type="number"
            min="0"
            max="10"
            step="0.25"
            required
            value={leg}
            onChange={(e) => setLeg(Number(e.target.value))}
          />
        </label>
      </div>
      <label>
        Total trip budget (£)
        <input
          type="number"
          min="0"
          max="100000"
          step="0.01"
          placeholder="Optional, excludes hotel & flights"
          value={budget}
          onChange={(e) => setBudget(e.target.value)}
        />
      </label>
      <small>
        Known costs plus explicit allowances are counted. Unknown prices cannot
        establish a verified total. No hotel start/return is assumed; each day
        starts at its first visit.
      </small>
      <details>
        <summary>More preferences</summary>
        <label className="check-row">
          <input
            type="checkbox"
            checked={meal}
            onChange={(e) => setMeal(e.target.checked)}
          />
          Include a 45-minute meal break
        </label>
        <label className="check-row">
          <input
            type="checkbox"
            checked={checked}
            onChange={(e) => setChecked(e.target.checked)}
          />
          Require verified date-specific hours
        </label>
        <label className="check-row">
          <input
            type="checkbox"
            checked={verifiedBudget}
            onChange={(e) => setVerifiedBudget(e.target.checked)}
          />
          Require a verified budget
        </label>
        <label className="check-row">
          <input
            type="checkbox"
            checked={accessibility}
            onChange={(e) => setAccessibility(e.target.checked)}
          />
          Accessible entry / routing required
        </label>
        <small>
          Live visiting and accessible routing checks are unavailable. Strict
          requirements may return a clarification or no feasible visits.
        </small>
        <fieldset>
          <legend>Leave out</legend>
          {[
            "museum",
            "church",
            "park",
            "monument",
            "castle",
            "historic_building",
          ].map((category) => (
            <label className="check-row" key={category}>
              <input
                type="checkbox"
                checked={excluded.includes(category)}
                onChange={(e) =>
                  setExcluded(
                    e.target.checked
                      ? [...excluded, category]
                      : excluded.filter((c) => c !== category),
                  )
                }
              />
              {category.replaceAll("_", " ")}
            </label>
          ))}
        </fieldset>
      </details>
      <label className="check-row consent">
        <input
          type="checkbox"
          checked={estimates}
          onChange={(e) => setEstimates(e.target.checked)}
        />
        <span>
          Allow estimated walking connections.
          <small>
            Estimates may miss rivers, barriers or closed paths. Hours and
            admission remain unverified.
          </small>
        </span>
      </label>
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      <button type="submit" className="primary" disabled={busy || !city}>
        {busy ? "Building your proposal…" : "Build a London proposal"}
        <Icon name="arrow" />
      </button>
    </form>
  );
}
