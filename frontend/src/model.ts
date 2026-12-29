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
export const demoInfeasible = () =>
  structuredClone(
    data.scenarios.find((s) => s.slug === "london-infeasible-walk")!.result
      .snapshot,
  ) as Snapshot;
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
export function distance(metres: number | null | undefined) {
  if (metres == null) return "Distance unknown";
  return metres < 1000
    ? `${metres} m`
    : `${new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 }).format(metres / 1000)} km`;
}

export function evidenceLabel(evidence: string) {
  return (
    {
      official_checked: "Checked against an official source",
      provider_reported: "Reported by provider",
      estimated: "Estimated",
      unknown: "Unverified",
    }[evidence] ?? evidence.replaceAll("_", " ")
  );
}
export const localTime = (value: string) =>
  new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/London",
  }).format(new Date(value));
type ReportedHours = {
  weekly?: Record<string, { start: string; end: string }[]>;
  dated?: Record<string, { start: string; end: string }[]>;
  evidence: string;
};

/** A visit day's reported opening hours, e.g. "10:00–17:30", or null when unknown. */
export function hoursOn(
  hours: ReportedHours | undefined,
  date: string,
): string | null {
  if (!hours || hours.evidence !== "provider_reported") return null;
  const day = (new Date(date + "T12:00:00Z").getUTCDay() + 6) % 7; // Monday = 0
  const windows = hours.dated?.[date] ?? hours.weekly?.[String(day)];
  if (!windows) return null;
  if (!windows.length) return "closed";
  return windows
    .map((w) => `${w.start.slice(0, 5)}–${w.end.slice(0, 5)}`)
    .join(", ");
}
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

/** An optional thing to do near a day's stops, quoted from the travel guide. */
export type Idea = {
  name: string;
  about: string | null;
  near: string;
  distanceM: number;
  url?: string;
  source: string;
  kind?: "event_listing" | "activity_listing";
};

type PlanEvidence = Run | Snapshot;
const evidenceEntries = (value: PlanEvidence) =>
  "days" in value ? (value.presentation ?? []) : (value.result?.results ?? []);

/** Operational copy comes from the saved validation report. */
export function visitingChecks(snapshot: Snapshot): string {
  const issues = new Set(snapshot.report.unknowns?.map((issue) => issue.code));
  const checks = [
    issues.has("HOURS_UNKNOWN") && "Some venue opening hours need checking.",
    issues.has("PRICE_UNKNOWN") && "Some admission or meal prices are unknown.",
    issues.has("ROUTE_ESTIMATED") && "Some connections use estimates.",
    issues.has("TRANSIT_WALKING_UNKNOWN") &&
      "Walking distances are incomplete on some connections.",
    issues.has("ACCESSIBILITY_UNSUPPORTED") &&
      "Confirm access for venues and the full journey.",
    "Ticket availability needs a separate check.",
  ];
  return checks.filter(Boolean).join(" ");
}

/** Things-to-do ideas from a live run, grouped by plan date. */
export function ideasByDate(current: PlanEvidence): Record<string, Idea[]> {
  const ideas: Record<string, Idea[]> = {};
  for (const receipt of evidenceEntries(current)) {
    if (receipt.tool !== "suggest_experiences") continue;
    const rows = (receipt.data as { ideas?: Record<string, unknown>[] } | null)
      ?.ideas;
    for (const row of Array.isArray(rows) ? rows : []) {
      const source = safeUrl(row.source);
      if (
        typeof row.date !== "string" ||
        typeof row.name !== "string" ||
        !source?.startsWith("https://en.wikivoyage.org/")
      )
        continue;
      (ideas[row.date] ??= []).push({
        name: row.name,
        about: typeof row.about === "string" ? row.about : null,
        near: typeof row.near === "string" ? row.near : "",
        distanceM: typeof row.distance_m === "number" ? row.distance_m : 0,
        url: safeUrl(row.url),
        source,
        ...(row.kind === "event_listing" || row.kind === "activity_listing"
          ? { kind: row.kind }
          : {}),
      });
    }
  }
  return ideas;
}

/** Food wishes from the understood trip request: diets and cuisines to try. */
export type FoodWishes = { diet: string[]; cuisines: string[] };

const words = (value: unknown): string[] =>
  Array.isArray(value)
    ? value
        .filter(
          (v): v is string => typeof v === "string" && /^[a-z_]{2,30}$/.test(v),
        )
        .map((v) => v.replaceAll("_", v === "gluten_free" ? "-" : " "))
    : [];

export function foodWishesOf(current: PlanEvidence): FoodWishes {
  for (const receipt of evidenceEntries(current)) {
    const request = (
      receipt.data as { request?: Record<string, unknown> } | null
    )?.request;
    if (receipt.tool === "understand_trip" && request)
      return { diet: words(request.diet), cuisines: words(request.cuisines) };
  }
  return { diet: [], cuisines: [] };
}

/**
 * A map search for restaurants near a stop. Only a link: the app neither fetches nor
 * checks restaurants, so the user sees the map provider's own current results.
 */
export function mealSearchUrl(near: string, words: string[] = []): string {
  const query = [...words, "restaurants near", near, "London"].join(" ");
  return (
    "https://www.google.com/maps/search/?api=1&query=" +
    encodeURIComponent(query.replace(/\s+/g, " ").trim())
  );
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
export function storyOf(current: PlanEvidence): Story | null {
  let story: Story | null = null;
  const take = () => (story ??= { overview: "", needs: [], stops: {} });
  for (const receipt of evidenceEntries(current)) {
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
