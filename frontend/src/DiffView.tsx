import type { Diff, Snapshot } from "./types";
import { localTime } from "./model";
export function DiffView({
  diff,
  before,
  after,
}: {
  diff: Diff;
  before: Snapshot | null;
  after: Snapshot;
}) {
  const old = new Map(
    before?.days.flatMap((d) => d.items).map((i) => [i.id, i]) ?? [],
  );
  const current = new Map(
    after.days.flatMap((d) => d.items).map((i) => [i.id, i]),
  );
  return (
    <div className="report">
      <p>{diff.reason}</p>
      <p>
        Based on revision {diff.base_revision}. Other days remain unchanged.
      </p>
      {diff.removed_item_ids.length > 0 && (
        <>
          <h3>Removed</h3>
          <ul>
            {diff.removed_item_ids.map((id) => (
              <li key={id}>
                {old.get(id)?.name ??
                  (before ? "Previous item " + id : "Loading previous visit…")}
              </li>
            ))}
          </ul>
        </>
      )}
      {diff.added_item_ids.length > 0 && (
        <>
          <h3>Added</h3>
          <ul>
            {diff.added_item_ids.map((id) => (
              <li key={id}>{current.get(id)?.name ?? "New item"}</li>
            ))}
          </ul>
        </>
      )}
      <p>{diff.preserved_item_ids.length} items kept exactly.</p>
      {diff.changed_items.map((change) => (
        <section key={change.id}>
          <h3>{change.after.name}</h3>
          <p>Changed: {change.fields.join(", ")}</p>
          {(change.fields.includes("start") ||
            change.fields.includes("end")) && (
            <p>
              {localTime(change.before.start)}–{localTime(change.before.end)} →{" "}
              {localTime(change.after.start)}–{localTime(change.after.end)}{" "}
              (Europe/London)
            </p>
          )}
        </section>
      ))}
    </div>
  );
}
