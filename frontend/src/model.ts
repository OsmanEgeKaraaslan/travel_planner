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

export type FoodSuggestion = {
  name: string;
  cuisine: string | null;
  tags?: string[];
};
export type FoodNearby = { nearPlace: string; suggestions: FoodSuggestion[] };

/** Restaurant suggestions the server fetched next to each day's meal break. */
export function foodByDate(current: Run): Record<string, FoodNearby> {
  const food: Record<string, FoodNearby> = {};
  for (const receipt of current.result?.results ?? []) {
    if (receipt.tool !== "search_restaurants") continue;
    const data = receipt.data as
      | {
          near?: { date?: unknown; near_place?: unknown };
          suggestions?: { name?: unknown; cuisine?: unknown; tags?: unknown }[];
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
        tags: Array.isArray(s.tags)
          ? s.tags.filter((t): t is string => typeof t === "string")
          : [],
      }));
    if (suggestions.length)
      food[when] = {
        nearPlace: String(data.near?.near_place ?? ""),
        suggestions,
      };
  }
  return food;
}

export type StopImage = {
  thumb_url: string;
  page_url: string;
  author: string;
  licence: string;
  licence_url: string;
};
export type StopNote = {
  why?: string;
  photoTip?: string | null;
  reason?: string;
  image?: StopImage | null;
};
export type NeedNote = {
  need: string;
  status: "applied" | "partly" | "not_applied" | "not_verifiable";
  detail: string;
  note?: string | null;
};
export type Story = {
  overview: string;
  needs: NeedNote[];
  stops: Record<string, StopNote>;
};

const imageOk = (value: unknown): value is StopImage => {
  const v = value as Partial<StopImage> | null;
  return (
    !!v &&
    typeof v.thumb_url === "string" &&
    /^https:\/\/(upload|thumb)\.wikimedia\.org\//.test(v.thumb_url) &&
    typeof v.page_url === "string" &&
    typeof v.author === "string" &&
    typeof v.licence === "string"
  );
};

/** The explanation, needs coverage and photos a live trip run recorded, if any. */
export function storyOf(current: Run): Story | null {
  let story: Story | null = null;
  const take = () => (story ??= { overview: "", needs: [], stops: {} });
  for (const receipt of current.result?.results ?? []) {
    const data = (receipt.data ?? {}) as Record<string, unknown>;
    if (receipt.tool === "understand_trip" && Array.isArray(data.needs))
      take().needs = data.needs as NeedNote[];
    if (receipt.tool === "select_trip" && Array.isArray(data.picks))
      for (const pick of data.picks as Record<string, unknown>[]) {
        const id = String(pick.id ?? "");
        if (!id) continue;
        const stop = (take().stops[id] ??= {});
        stop.reason = typeof pick.reason === "string" ? pick.reason : undefined;
        stop.image = imageOk(pick.image) ? pick.image : null;
      }
    if (receipt.tool === "narrate_trip") {
      const s = take();
      s.overview = typeof data.overview === "string" ? data.overview : "";
      if (Array.isArray(data.needs)) s.needs = data.needs as NeedNote[];
      for (const row of (data.stops ?? []) as Record<string, unknown>[]) {
        const id = String(row.place_id ?? "");
        if (!id) continue;
        const stop = (s.stops[id] ??= {});
        stop.why = typeof row.why === "string" ? row.why : undefined;
        stop.photoTip =
          typeof row.photo_tip === "string" ? row.photo_tip : null;
      }
    }
  }
  return story;
}
