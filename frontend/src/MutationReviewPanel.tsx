import { useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import { DiffView } from "./DiffView";
import { localTime } from "./model";
import type { Review } from "./types";

export function MutationReviewPanel({
  id,
  onResolved,
  onDismiss,
}: {
  id: string;
  onResolved: (review: Review) => void;
  onDismiss: () => void;
}) {
  const [review, setReview] = useState<Review | null>(null);
  const [accept, setAccept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let ignore = false;
    setReview(null);
    setAccept(false);
    setError("");
    api
      .review(id)
      .then((value) => {
        if (!ignore) setReview(value);
      })
      .catch((e) => {
        if (!ignore) setError(errorMessage(e));
      });
    return () => {
      ignore = true;
    };
  }, [id]);
  async function decide(approved: boolean) {
    if (!review || busy) return;
    setBusy(true);
    setError("");
    try {
      const resolved = await api.decideReview(id, {
        action_hash: review.action_hash,
        approved,
        accept_provisional: approved && accept,
      });
      setReview(resolved);
      onResolved(resolved);
    } catch (e) {
      setError(errorMessage(e));
      // A dropped response must not cause an automatic repeated write.
      try {
        setReview(await api.review(id));
      } catch {
        /* Keep the previous view. */
      }
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mutation-review">
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      {!review && error && (
        <button className="secondary" onClick={onDismiss}>
          Dismiss unavailable review
        </button>
      )}
      {!review ? (
        <p role="status">Loading the saved change review…</p>
      ) : (
        <>
          <p>
            This is a saved proposal. Approving applies only the change shown
            here.
          </p>
          <p className="fine-print">
            Review status: {review.status}. Expires{" "}
            {new Date(review.expires_at).toLocaleString()}.
          </p>
          {review.diff ? (
            <DiffView
              diff={review.diff}
              before={review.before}
              after={review.snapshot}
            />
          ) : (
            <>
              <h3>Save this itinerary</h3>
              {review.snapshot.days.map((day) => (
                <section key={day.id}>
                  <h4>{day.date}</h4>
                  <ul>
                    {day.items.map((item) => (
                      <li key={item.id}>
                        {item.name} · {localTime(item.start)}–
                        {localTime(item.end)}
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </>
          )}
          <p>
            Validation: {review.snapshot.report.status}. Unknown hours, prices
            and estimated connections stay unverified.
          </p>
          {review.status === "pending" ? (
            <>
              {review.snapshot.report.status === "provisional" && (
                <label className="check-row consent">
                  <input
                    type="checkbox"
                    checked={accept}
                    onChange={(e) => setAccept(e.target.checked)}
                    disabled={busy}
                  />
                  <span>
                    I accept the unverified facts and estimates in this reviewed
                    change.
                  </span>
                </label>
              )}
              <button
                className="primary"
                disabled={
                  busy ||
                  (review.snapshot.report.status === "provisional" && !accept)
                }
                onClick={() => void decide(true)}
              >
                {busy ? "Applying decision…" : "Approve this exact change"}
              </button>
              <button
                className="secondary"
                disabled={busy}
                onClick={() => void decide(false)}
              >
                Reject this change
              </button>
            </>
          ) : (
            <button className="secondary" onClick={() => onResolved(review)}>
              {review.result ? "Load reviewed revision" : "Dismiss review"}
            </button>
          )}
        </>
      )}
    </div>
  );
}
