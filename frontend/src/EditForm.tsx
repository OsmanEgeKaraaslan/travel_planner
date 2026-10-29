import { useState } from "react";
import { api, errorMessage } from "./api";
import type { Edit, Hit, Snapshot } from "./types";
export function EditForm({
  edit,
  snapshot,
  busy,
  onApply,
  onReview,
}: {
  edit: Edit;
  snapshot: Snapshot;
  busy: boolean;
  onApply: (edit: Edit) => void;
  onReview?: (edit: Edit) => void;
}) {
  const [accept, setAccept] = useState(false);
  const [query, setQuery] = useState("architecture");
  const [options, setOptions] = useState<Hit[]>([]);
  const [chosen, setChosen] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const target = snapshot.days
    .flatMap((d) => d.items)
    .find((i) => i.id === edit.item_id);
  const used = new Set(
    snapshot.days.flatMap((d) => d.items).map((i) => i.place_id),
  );
  const provisional = snapshot.report.status === "provisional";
  async function search() {
    setLoading(true);
    setError("");
    try {
      const response = await api.places(
        query,
        snapshot.constraints.destination_id,
        [...used].filter((id): id is string => !!id),
      );
      setOptions(response.results);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }
  return (
    <div className="edit-form">
      <p>
        {edit.action === "replace"
          ? "Find a sourced alternative for"
          : edit.action === "remove"
            ? "Remove"
            : edit.action === "lock"
              ? "Lock the exact time of"
              : "Reorder visits on this day."}{" "}
        {target && <strong>{target.name}</strong>}
      </p>
      <p className="fine-print">
        Other days stay unchanged. All changes are checked by the planner; if
        the edit cannot fit, your saved version is kept.
      </p>
      {edit.action === "replace" && (
        <>
          <form
            className="replacement-search"
            onSubmit={(e) => {
              e.preventDefault();
              void search();
            }}
          >
            <label>
              Replacement interests
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                required
                maxLength={240}
              />
            </label>
            <button className="secondary" disabled={loading}>
              {loading ? "Searching…" : "Find alternatives"}
            </button>
          </form>
          <fieldset className="replacement-options">
            <legend>Choose a replacement</legend>
            {options.map((place) => (
              <label key={place.id} className="check-row">
                <input
                  type="radio"
                  name="replacement"
                  value={place.id}
                  checked={chosen === place.id}
                  onChange={() => setChosen(place.id)}
                />
                <span>
                  {place.name}
                  <small>
                    {place.category?.replaceAll("_", " ")} · hours and admission
                    unknown
                  </small>
                </span>
              </label>
            ))}
            {options.length === 0 && (
              <p>
                Search for alternatives from the London catalogue. Places
                already in this trip are excluded.
              </p>
            )}
          </fieldset>
        </>
      )}
      {edit.action === "reorder" && (
        <ol className="edit-order">
          {edit.ordered_item_ids?.map((id) => (
            <li key={id}>
              {
                snapshot.days.flatMap((d) => d.items).find((i) => i.id === id)
                  ?.name
              }
            </li>
          ))}
        </ol>
      )}
      {provisional && (
        <label className="check-row consent">
          <input
            type="checkbox"
            checked={accept}
            onChange={(e) => setAccept(e.target.checked)}
          />
          <span>
            I accept that this edit retains unverified hours, prices and
            estimated connections.
          </span>
        </label>
      )}
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      <button
        className="primary"
        disabled={
          busy ||
          (provisional && !accept) ||
          (edit.action === "replace" && !chosen)
        }
        onClick={() =>
          onApply({
            ...edit,
            replacement_place_id: chosen || null,
            accept_provisional: accept,
          })
        }
      >
        {busy ? "Checking change…" : "Apply " + edit.action}
      </button>
      {onReview && (
        <button
          className="secondary"
          disabled={busy || (edit.action === "replace" && !chosen)}
          onClick={() =>
            onReview({
              ...edit,
              replacement_place_id: chosen || null,
              accept_provisional: false,
            })
          }
        >
          Preview change before applying
        </button>
      )}
    </div>
  );
}
