import data from "./generated/demo.json";
import type { Hit, Run, Snapshot } from "./types";
export const demo = data;
export const demoPlan = () =>
  structuredClone(
    data.scenarios.find((s) => s.slug === "london-provisional-plan")!.result
      .snapshot,
  ) as Snapshot;
export const demoEdit = () =>
  structuredClone(
    data.scenarios.find((s) => s.slug === "london-narrow-edit")!.result,
  ) as { snapshot: Snapshot; diff: import("./types").Diff };
export function demoHits(kind: "place" | "destination"): Hit[] {
  const scenario = data.scenarios.find(
    (s) =>
      s.slug ===
      (kind === "place" ? "london-interests" : "destination-discovery"),
  )!;
  return structuredClone(scenario.result.data?.results ?? []) as Hit[];
}
export function money(pence: number | null | undefined) {
  return pence == null
    ? "Unknown"
    : new Intl.NumberFormat("en-GB", {
        style: "currency",
        currency: "GBP",
      }).format(pence / 100);
}
export const localTime = (value: string) =>
  new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/London",
  }).format(new Date(value));
export const dayLabel = (date: string) =>
  new Intl.DateTimeFormat("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "Europe/London",
  }).format(new Date(date + "T12:00:00Z"));
export function safeUrl(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) &&
      !url.username &&
      !url.password
      ? url.href
      : undefined;
  } catch {
    return undefined;
  }
}
export function storageIds() {
  try {
    const ids = JSON.parse(localStorage.getItem("fieldtrip:ids:v1") ?? "{}");
    return Object.fromEntries(
      Object.entries(ids).filter(
        ([key, value]) =>
          ["trip", "conversation", "run", "review"].includes(key) &&
          typeof value === "string" &&
          /^[0-9a-f-]{36}$/i.test(value),
      ),
    ) as Record<string, string>;
  } catch {
    return {};
  }
}
export function remember(
  key: "trip" | "conversation" | "run" | "review",
  id?: string,
) {
  try {
    const ids = storageIds();
    if (id) ids[key] = id;
    else delete ids[key];
    localStorage.setItem("fieldtrip:ids:v1", JSON.stringify(ids));
  } catch {
    /* Session still works without storage. */
  }
}
export function forgetStorage() {
  try {
    localStorage.removeItem("fieldtrip:ids:v1");
  } catch {
    /* Nothing stored. */
  }
}

/** The proposal a live run generated, if any (newest itinerary receipt wins). */
export function proposalIdOf(current: Run): string | null {
  const receipts = current.result?.results ?? [];
  for (const receipt of [...receipts].reverse()) {
    if (receipt.tool !== "generate_or_optimize_itinerary") continue;
    const data = receipt.data as { proposal_id?: unknown } | null | undefined;
    if (data && typeof data.proposal_id === "string") return data.proposal_id;
  }
  return null;
}

/** A loop guard ended a run that already has usable results: not a failure. */
export function softStop(current: Run): boolean {
  const code = current.result?.code;
  return (
    current.status === "partial" &&
    (code === "REPEATED_ACTION" ||
      code === "LLM_LIMIT" ||
      code === "INVALID_MODEL_ACTION") &&
    (current.result?.results ?? []).some(
      (r) =>
        r.status === "ok" ||
        (r.tool === "generate_or_optimize_itinerary" &&
          proposalIdOf(current) !== null),
    )
  );
}

export type FoodSuggestion = { name: string; cuisine: string | null };
export type FoodNearby = { nearPlace: string; suggestions: FoodSuggestion[] };

/** Restaurant suggestions the server fetched next to each day's meal break. */
export function foodByDate(current: Run): Record<string, FoodNearby> {
  const food: Record<string, FoodNearby> = {};
  for (const receipt of current.result?.results ?? []) {
    if (receipt.tool !== "search_restaurants") continue;
    const data = receipt.data as
      | {
          near?: { date?: unknown; near_place?: unknown };
          suggestions?: { name?: unknown; cuisine?: unknown }[];
        }
      | null
      | undefined;
    const when = data?.near?.date;
    if (typeof when !== "string" || !Array.isArray(data?.suggestions)) continue;
    const suggestions = data.suggestions
      .filter((s) => typeof s.name === "string")
      .map((s) => ({
        name: s.name as string,
        cuisine: typeof s.cuisine === "string" ? s.cuisine : null,
      }));
    if (suggestions.length)
      food[when] = {
        nearPlace: String(data.near?.near_place ?? ""),
        suggestions,
      };
  }
  return food;
}
