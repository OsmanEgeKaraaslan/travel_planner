import type { Day, Item, Snapshot } from "./types";
import {
  dayLabel,
  distance,
  evidenceLabel,
  hoursOn,
  localTime,
  mealSearchUrl,
  money,
} from "./model";
import type { FoodWishes, Idea, StopNote } from "./model";
import { Icon } from "./Icon";
export function Timeline({
  snapshot,
  dayIndex,
  setDay,
  selected,
  onSelect,
  onDetails,
  onEdit,
  editable,
  notes = {},
  food = { diet: [], cuisines: [] },
  ideas = [],
}: {
  snapshot: Snapshot;
  dayIndex: number;
  setDay: (day: number) => void;
  selected: string | null;
  onSelect: (id: string) => void;
  onDetails: (placeId: string) => void;
  onEdit: (
    action: "replace" | "remove" | "lock" | "reorder",
    day: Day,
    item?: Item,
    direction?: number,
  ) => void;
  editable: boolean;
  notes?: Record<string, StopNote>;
  food?: FoodWishes;
  ideas?: Idea[];
}) {
  const day = snapshot.days[dayIndex] ?? snapshot.days[0];
  // Meals are numbered across the trip so requested cuisines take turns.
  const earlierMeals = snapshot.days
    .slice(0, snapshot.days.indexOf(day))
    .flatMap((d) => d.items)
    .filter((i) => i.kind === "break").length;
  const meal = (item: Item) => {
    const at = day.items.indexOf(item);
    const before = day.items.slice(0, at).filter((i) => i.kind === "visit");
    const after = day.items.slice(at + 1).filter((i) => i.kind === "visit");
    const near = (before.at(-1) ?? after[0])?.name;
    const number =
      earlierMeals +
      day.items.slice(0, at).filter((i) => i.kind === "break").length;
    const cuisine = food.cuisines.length
      ? [food.cuisines[number % food.cuisines.length]]
      : [];
    return {
      title: /dinner/i.test(item.name) ? "Dinner break" : "Lunch break",
      near,
      words: [...food.diet, ...cuisine],
    };
  };
  const totals = snapshot.report.totals_by_day?.[day.date];
  const hasKnownPrices = day.items.some(
    (item) =>
      item.price_pence != null &&
      ["official_checked", "provider_reported"].includes(item.price_evidence),
  );
  const visits = day.items.filter((i) => i.kind === "visit");
  const reportedRoutes = day.legs.filter((leg) =>
    ["provider_reported", "official_checked"].includes(leg.evidence),
  ).length;
  const walkUnknown =
    day.legs.some(
      (leg) =>
        (leg.mode === "walk" && leg.distance_m == null) ||
        (leg.mode === "transit" && !leg.segments?.length),
    ) ||
    (snapshot.report.unknowns ?? []).some(
      (issue) =>
        issue.code === "TRANSIT_WALKING_UNKNOWN" &&
        day.legs.some((leg) => issue.item_ids?.includes(leg.to_id)),
    );
  return (
    <>
      <div className="day-tabs" role="tablist" aria-label="Itinerary days">
        {snapshot.days.map((d, index) => (
          <button
            role="tab"
            tabIndex={index === dayIndex ? 0 : -1}
            aria-selected={index === dayIndex}
            aria-controls="day-panel"
            id={"day-tab-" + index}
            key={d.id}
            onClick={() => setDay(index)}
            onKeyDown={(event) => {
              const next =
                event.key === "ArrowRight"
                  ? (index + 1) % snapshot.days.length
                  : event.key === "ArrowLeft"
                    ? (index + snapshot.days.length - 1) % snapshot.days.length
                    : event.key === "Home"
                      ? 0
                      : event.key === "End"
                        ? snapshot.days.length - 1
                        : null;
              if (next !== null) {
                event.preventDefault();
                setDay(next);
                document.getElementById("day-tab-" + next)?.focus();
              }
            }}
          >
            <span>Day {index + 1}</span>
            <small>{dayLabel(d.date)}</small>
          </button>
        ))}
      </div>
      <div
        id="day-panel"
        role="tabpanel"
        aria-labelledby={"day-tab-" + dayIndex}
      >
        <div className="day-summary">
          <span>
            <Icon name="clock" size={14} /> All times Europe/London
          </span>
          <span>
            {visits.length} visits
            {day.legs.length > 0 &&
              ` · ${reportedRoutes}/${day.legs.length} routes checked`}
            {walkUnknown
              ? " · Walking distance incomplete"
              : totals && day.legs.some((leg) => leg.mode !== "drive")
                ? ` · ${distance(totals.walk_m)} connecting walk`
                : ""}
          </span>
        </div>
        {visits.length === 0 && (
          <p className="empty-state">
            No visits fit this day within the bounded search and current
            constraints. Free time is left open.
          </p>
        )}
        <ol className="timeline">
          {day.items.map((item) => {
            const exterior =
              item.visit_kind === "exterior" ||
              item.visit_kind === "event_venue";
            const leg = day.legs.find(
              (connection) =>
                connection.to_id !== "end" &&
                day.items.find(
                  (entry) =>
                    Date.parse(entry.start) >= Date.parse(connection.end),
                )?.id === item.id,
            );
            const index = visits.findIndex((i) => i.id === item.id);
            return (
              <li key={item.id} data-item-id={item.id}>
                {leg && (
                  <div className="travel-row">
                    <span className="travel-line" />
                    <span>
                      {Math.ceil(leg.duration_s / 60)} min{" "}
                      {leg.segments?.length
                        ? [
                            ...new Set(
                              leg.segments.map((segment) => segment.mode),
                            ),
                          ]
                            .map((mode) => mode.replaceAll("-", " "))
                            .join(" + ")
                        : leg.mode}{" "}
                      {leg.mode === "walk" && `· ${distance(leg.distance_m)} `}
                      <em>{evidenceLabel(leg.evidence)}</em>
                      {leg.requested_at &&
                        ` · Checked for ${localTime(leg.requested_at)}`}
                      {leg.step_free_requested &&
                        " · Step-free to vehicle requested"}
                    </span>
                  </div>
                )}
                <article
                  className={
                    "timeline-item " +
                    (item.kind === "break" ? "meal-item " : "") +
                    (selected === item.id ? "is-selected" : "")
                  }
                >
                  <div className="time-col">
                    <strong>{localTime(item.start)}</strong>
                    <span>{localTime(item.end)}</span>
                  </div>
                  <div className="visit-content">
                    <div className="visit-heading">
                      <span className="timeline-number">
                        {item.kind === "break" ? "☕" : index + 1}
                      </span>
                      {item.kind === "visit" ? (
                        <button
                          className="visit-title"
                          aria-pressed={selected === item.id}
                          onClick={() => onSelect(item.id)}
                        >
                          {item.name}
                        </button>
                      ) : (
                        <h3>
                          {meal(item).title}
                          {meal(item).near ? ` · near ${meal(item).near}` : ""}
                        </h3>
                      )}
                      {(item.locked || item.fixed) && (
                        <span className="lock-label">
                          <Icon name="lock" size={14} />
                          {item.locked ? "Locked" : "Fixed"}
                        </span>
                      )}
                    </div>
                    {item.kind === "break" && meal(item).near && (
                      <p className="meal-search">
                        <a
                          href={mealSearchUrl(
                            meal(item).near!,
                            meal(item).words,
                          )}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Find {[...meal(item).words, "restaurants"].join(" ")}{" "}
                          nearby ↗
                        </a>{" "}
                        <small>
                          Google Maps search · restaurants are not checked by
                          this app
                        </small>
                      </p>
                    )}
                    {item.kind === "visit" && (
                      <p>
                        {item.duration_evidence === "estimated"
                          ? "Estimated visit duration"
                          : evidenceLabel(item.duration_evidence)}
                        {item.entry_buffer_minutes
                          ? ` · ${item.entry_buffer_minutes} min entry buffer included`
                          : ""}
                      </p>
                    )}
                    <div className="visit-meta">
                      {exterior ? (
                        <span>
                          {item.visit_kind === "event_venue"
                            ? "Exterior only · performances not checked"
                            : "Exterior only"}
                        </span>
                      ) : (
                        <span>
                          {item.kind === "break" ? "Meal" : "Admission"}:{" "}
                          {item.price_pence == null
                            ? "price unknown"
                            : `${money(item.price_pence)} · ${item.price_evidence === "estimated" ? "allowance" : evidenceLabel(item.price_evidence)}`}
                        </span>
                      )}
                      {item.kind === "visit" &&
                        !exterior &&
                        (() => {
                          const reported = hoursOn(
                            snapshot.candidates.find(
                              (c) => c.id === item.place_id,
                            )?.hours,
                            day.date,
                          );
                          return reported ? (
                            <span
                              className="uncertain-dot"
                              title="Reported by OpenStreetMap contributors; holiday hours and changes are not checked"
                            >
                              {reported === "closed"
                                ? "Reported closed this day"
                                : `Reported hours ${reported} (OpenStreetMap)`}
                            </span>
                          ) : (
                            <span className="uncertain-dot">
                              {item.visit_kind === "unknown"
                                ? "Public access and hours unverified"
                                : "Hours unverified"}
                            </span>
                          );
                        })()}
                    </div>
                    {item.kind === "visit" &&
                      item.place_id &&
                      notes[item.place_id] &&
                      (() => {
                        const note = notes[item.place_id!];
                        return (
                          <div className="stop-story">
                            {note.image && (
                              <figure>
                                <img
                                  src={note.image.thumb_url}
                                  alt={item.name}
                                  loading="lazy"
                                  referrerPolicy="no-referrer"
                                />
                                <figcaption>
                                  <a
                                    href={note.image.page_url}
                                    target="_blank"
                                    rel="noreferrer"
                                  >
                                    {note.image.author}
                                  </a>{" "}
                                  ·{" "}
                                  {note.image.licence_url ? (
                                    <a
                                      href={note.image.licence_url}
                                      target="_blank"
                                      rel="noreferrer"
                                    >
                                      {note.image.licence}
                                    </a>
                                  ) : (
                                    note.image.licence
                                  )}{" "}
                                  · Wikimedia Commons
                                </figcaption>
                              </figure>
                            )}
                            {(note.why || note.reason) && (
                              <p>{note.why || note.reason}</p>
                            )}
                            {note.photoTip && (
                              <p className="photo-tip">📷 {note.photoTip}</p>
                            )}
                          </div>
                        );
                      })()}
                    {item.kind === "visit" && (
                      <div className="visit-actions">
                        <button
                          className="text-button"
                          onClick={() => onDetails(item.place_id!)}
                        >
                          Sources & visiting info
                        </button>
                        {editable && (
                          <>
                            <button
                              className="text-button"
                              disabled={item.locked || item.fixed}
                              onClick={() => onEdit("replace", day, item)}
                            >
                              Replace
                            </button>
                            <button
                              className="text-button"
                              disabled={item.locked || item.fixed}
                              onClick={() => onEdit("remove", day, item)}
                            >
                              Remove
                            </button>
                            <button
                              className="text-button"
                              disabled={item.locked || item.fixed}
                              onClick={() => onEdit("lock", day, item)}
                            >
                              Lock
                            </button>
                            <button
                              className="icon-button"
                              aria-label={"Move " + item.name + " earlier"}
                              disabled={
                                index === 0 || item.locked || item.fixed
                              }
                              onClick={() => onEdit("reorder", day, item, -1)}
                            >
                              ↑
                            </button>
                            <button
                              className="icon-button"
                              aria-label={"Move " + item.name + " later"}
                              disabled={
                                index === visits.length - 1 ||
                                item.locked ||
                                item.fixed
                              }
                              onClick={() => onEdit("reorder", day, item, 1)}
                            >
                              ↓
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                </article>
              </li>
            );
          })}
        </ol>
        {ideas.length > 0 && (
          <section className="day-ideas" aria-label="Things to do nearby">
            <h3>If you have time: things to do nearby</h3>
            <ul>
              {ideas.map((idea) => (
                <li key={idea.name}>
                  <strong>
                    {idea.url ? (
                      <a href={idea.url} target="_blank" rel="noreferrer">
                        {idea.name}
                      </a>
                    ) : (
                      idea.name
                    )}
                  </strong>{" "}
                  <span>
                    · {(idea.distanceM / 1000).toFixed(1)} km from {idea.near}
                  </span>
                  {idea.about && <p>{idea.about}</p>}
                  <small>
                    {idea.kind === "event_listing" &&
                      "Event listing · date and tickets unverified · "}
                    <a href={idea.source} target="_blank" rel="noreferrer">
                      Wikivoyage
                    </a>
                  </small>
                </li>
              ))}
            </ul>
            <small>
              Guide excerpts licensed CC BY-SA 4.0. Check times and tickets
              before going.
            </small>
          </section>
        )}
        {(() => {
          // Route providers' licences require their attribution wherever legs are shown.
          const credits = [
            ...new Set(day.legs.flatMap((l) => l.attribution ?? [])),
          ];
          return credits.length ? (
            <p className="route-attribution">
              Travel times: {credits.join(" · ")}
            </p>
          ) : null;
        })()}
        {day.legs
          .filter((l) => l.to_id === "end")
          .map((leg) => (
            <p className="travel-row" key="return">
              Return to your end point · {Math.ceil(leg.duration_s / 60)} min ·{" "}
              {evidenceLabel(leg.evidence)}
            </p>
          ))}
        <div className="cost-summary">
          <span>
            Checked admission and meals
            <strong>
              {!totals
                ? "Not calculated"
                : hasKnownPrices
                  ? money(totals.known_cost_pence)
                  : "No checked prices"}
            </strong>
          </span>
          <span>
            Estimated allowances
            <strong>
              {totals ? money(totals.estimated_cost_pence) : "Not calculated"}
            </strong>
          </span>
          <span>
            Unknown prices
            <strong>{totals?.unknown_cost_count ?? "Not calculated"}</strong>
          </span>
        </div>
        <p className="fine-print">
          Street connections only; walking inside venues is unknown. No tickets
          or meals are booked. Unknown prices prevent a verified total.
        </p>
      </div>
    </>
  );
}
