import { useState } from "react";
import { api, errorMessage } from "./api";
import { forgetStorage } from "./model";

// Revokes the session server-side; its records are erased by the daily purge.
export function DeleteData() {
  const [state, setState] = useState<"idle" | "confirm" | "busy" | "done">(
    "idle",
  );
  const [error, setError] = useState("");
  if (state === "done")
    return (
      <span role="status">
        Session deleted. Remaining records are erased within 24 hours.{" "}
        <a href="/">Start again</a>
      </span>
    );
  if (state === "idle")
    return (
      <button className="text-button" onClick={() => setState("confirm")}>
        Delete my data
      </button>
    );
  return (
    <span role="group" aria-label="Confirm data deletion">
      {error && <span role="alert">{error} </span>}
      Delete all trips and messages?{" "}
      <button
        className="text-button"
        disabled={state === "busy"}
        onClick={async () => {
          setState("busy");
          setError("");
          try {
            await api.forget();
            forgetStorage();
            setState("done");
          } catch (cause) {
            setError(errorMessage(cause));
            setState("confirm");
          }
        }}
      >
        Yes, delete
      </button>{" "}
      <button
        className="text-button"
        disabled={state === "busy"}
        onClick={() => setState("idle")}
      >
        Cancel
      </button>
    </span>
  );
}
