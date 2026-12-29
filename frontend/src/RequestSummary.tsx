import { dayLabel, distance, money } from "./model";
import type { Snapshot } from "./types";

export function RequestSummary({
  constraints: request,
}: {
  constraints: Snapshot["constraints"];
}) {
  const count = request.days;
  const party = request.adults === 1 ? "1 adult" : `${request.adults} adults`;
  const window = request.daily_window;
  const modes = {
    walk: "Walking",
    transit: "Public transport",
    drive: "Driving",
  };
  return (
    <section
      className="request-summary"
      aria-labelledby="request-summary-title"
    >
      <h2 id="request-summary-title">Trip request</h2>
      <dl>
        <div>
          <dt>Dates</dt>
          <dd>
            {count} {count === 1 ? "day" : "days"} from{" "}
            {dayLabel(request.date_from)}
            {window &&
              ` · ${window.start.slice(0, 5)}–${window.end.slice(0, 5)}`}
          </dd>
        </div>
        <div>
          <dt>Adults and pace</dt>
          <dd>
            {party} · {request.pace === "normal" ? "Standard" : request.pace}{" "}
            pace
          </dd>
        </div>
        <div>
          <dt>Travel</dt>
          <dd>
            {modes[request.mode]} ·{" "}
            {request.allow_estimated_walking
              ? "Estimates allowed"
              : "No route estimates"}
            {request.accessibility_required && " · Accessible travel requested"}
          </dd>
        </div>
        {request.mode !== "drive" && (
          <div>
            <dt>Walking limits</dt>
            <dd>
              {distance(request.max_walk_m_leg)} per leg ·{" "}
              {distance(request.max_walk_m_day)} per day
            </dd>
          </div>
        )}
        {(request.budget_pence != null || request.day_budget_pence != null) && (
          <div>
            <dt>Budget limits</dt>
            <dd>
              {[
                request.budget_pence != null &&
                  `${money(request.budget_pence)} total`,
                request.day_budget_pence != null &&
                  `${money(request.day_budget_pence)} per day`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </dd>
          </div>
        )}
      </dl>
    </section>
  );
}
