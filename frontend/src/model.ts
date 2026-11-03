import data from "./generated/demo.json";
import type { Hit, Snapshot } from "./types";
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
