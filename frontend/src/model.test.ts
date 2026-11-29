import { describe, expect, it } from "vitest";
import { clusterPlaces } from "./map-layout";
import {
  demoEdit,
  demoPlan,
  foodWishesOf,
  ideasByDate,
  hoursOn,
  mealSearchUrl,
  localTime,
  money,
  proposalIdOf,
  softStop,
  storyOf,
  remember,
  safeUrl,
  storageIds,
} from "./model";
import type { Run } from "./types";
describe("Presentation truth and source safety", () => {
  it("groups overlapping map targets without moving coordinates or losing IDs", () => {
    const places = [
      { id: "a", name: "A", latitude: 1, longitude: 1 },
      { id: "b", name: "B", latitude: 1, longitude: 2 },
      { id: "c", name: "C", latitude: 20, longitude: 20 },
    ];
    const original = JSON.stringify(places);
    const groups = clusterPlaces(places, (p) => ({
      x: p.longitude * 10,
      y: p.latitude * 10,
    }));
    expect(groups.map((group) => group.map((p) => p.id))).toEqual([
      ["a", "b"],
      ["c"],
    ]);
    expect(JSON.stringify(places)).toBe(original);
  });
  it("keeps unknown money distinct from supported zero", () => {
    expect(money(null)).toBe("Unknown");
    expect(money(0)).toBe("£0.00");
    expect(money(1234)).toBe("£12.34");
  });
  it("uses the destination timezone through DST, not the host timezone", () => {
    expect(localTime("2027-03-28T01:30:00Z")).toBe("02:30");
    expect(localTime("2027-10-31T01:30:00Z")).toBe("01:30");
  });
  it.each([
    "javascript:alert(1)",
    "data:text/html,evil",
    "//example.org",
    "https://user:password@example.org",
    "file:///secret",
  ])("rejects an unsafe source URL: %s", (value) =>
    expect(safeUrl(value)).toBeUndefined(),
  );
  it("retains safe external links", () =>
    expect(safeUrl("https://www.wikidata.org/wiki/Q84")).toBe(
      "https://www.wikidata.org/wiki/Q84",
    ));
  it("persists only resource UUIDs and never CSRF tokens or arbitrary paths", () => {
    const id = "12345678-1234-1234-1234-123456789abc";
    remember("trip", id);
    expect(storageIds()).toEqual({ trip: id });
    localStorage.setItem(
      "fieldtrip:ids:v1",
      JSON.stringify({ trip: "../../evil", csrf: "secret", conversation: id }),
    );
    expect(storageIds()).toEqual({ conversation: id });
  });
  it("does not mutate static artifacts and preserves the unrelated demo day", () => {
    const before = demoPlan();
    const after = demoEdit();
    expect(after.snapshot.days[1]).toEqual(before.days[1]);
    before.days[0].items.length = 0;
    expect(demoPlan().days[0].items.length).toBeGreaterThan(0);
    expect(after.diff.removed_item_ids).toHaveLength(1);
  });
});

describe("proposalIdOf", () => {
  const run = (results: unknown[]) =>
    ({ status: "partial", result: { results } }) as unknown as Run;
  it("returns the newest live itinerary proposal", () => {
    expect(
      proposalIdOf(
        run([
          { tool: "search_destinations", data: { results: [] } },
          {
            tool: "generate_or_optimize_itinerary",
            data: { proposal_id: "a" },
          },
          {
            tool: "generate_or_optimize_itinerary",
            data: { proposal_id: "b" },
          },
        ]),
      ),
    ).toBe("b");
  });
  it("ignores runs without a generated itinerary", () => {
    expect(proposalIdOf(run([{ tool: "search_places", data: {} }]))).toBeNull();
    expect(
      proposalIdOf(
        run([{ tool: "generate_or_optimize_itinerary", data: null }]),
      ),
    ).toBeNull();
    expect(proposalIdOf({ status: "queued" } as unknown as Run)).toBeNull();
  });
});

describe("softStop", () => {
  const run = (code: string | null, results: unknown[], status = "partial") =>
    ({ status, result: { code, results } }) as unknown as Run;
  const found = { tool: "search_places", status: "ok", data: { results: [] } };
  it("treats loop guards with usable results as a notice", () => {
    expect(softStop(run("REPEATED_ACTION", [found]))).toBe(true);
    expect(softStop(run("LLM_LIMIT", [found]))).toBe(true);
  });
  it("keeps real failures and empty runs as errors", () => {
    expect(softStop(run("REPEATED_ACTION", []))).toBe(false);
    expect(softStop(run("BUDGET_DENIED", [found]))).toBe(false);
    expect(softStop(run("REPEATED_ACTION", [found], "failed"))).toBe(false);
  });
});

describe("hoursOn", () => {
  const hours = {
    evidence: "provider_reported",
    weekly: {
      "4": [{ start: "10:00:00", end: "20:30:00" }],
      "5": [{ start: "10:00:00", end: "17:00:00" }],
    },
    dated: { "2026-12-25": [] },
  };
  it("reads the visit day's reported hours, closures first", () => {
    expect(hoursOn(hours, "2026-12-18")).toBe("10:00–20:30"); // a Friday
    expect(hoursOn(hours, "2026-12-19")).toBe("10:00–17:00");
    expect(hoursOn(hours, "2026-12-25")).toBe("closed");
    expect(hoursOn(hours, "2026-12-20")).toBeNull(); // no rule for Sunday
    expect(hoursOn({ ...hours, evidence: "unknown" }, "2026-12-18")).toBeNull();
  });
});

describe("ideasByDate", () => {
  it("keeps guide ideas with a Wikivoyage source, grouped by date", () => {
    const current = {
      status: "completed",
      result: {
        results: [
          {
            tool: "suggest_experiences",
            data: {
              ideas: [
                {
                  date: "2026-12-18",
                  name: "Thames river walk",
                  about: "Riverside path.",
                  near: "Tower Bridge",
                  distance_m: 300,
                  url: "javascript:alert(1)",
                  source: "https://en.wikivoyage.org/wiki/London/South_Bank",
                },
                {
                  date: "2026-12-18",
                  name: "Spoofed",
                  source: "https://evil.test/",
                },
              ],
            },
          },
        ],
      },
    } as unknown as Run;
    expect(ideasByDate(current)).toEqual({
      "2026-12-18": [
        {
          name: "Thames river walk",
          about: "Riverside path.",
          near: "Tower Bridge",
          distanceM: 300,
          url: undefined,
          source: "https://en.wikivoyage.org/wiki/London/South_Bank",
        },
      ],
    });
  });
});

describe("meal search links", () => {
  it("reads diets and cuisines from the understood request only", () => {
    const current = {
      status: "completed",
      result: {
        results: [
          {
            tool: "understand_trip",
            data: {
              request: {
                diet: ["halal", "gluten_free", 7, "bad value!"],
                cuisines: ["fish_and_chips"],
              },
            },
          },
        ],
      },
    } as unknown as Run;
    expect(foodWishesOf(current)).toEqual({
      diet: ["halal", "gluten-free"],
      cuisines: ["fish and chips"],
    });
    expect(foodWishesOf({ status: "completed" } as Run)).toEqual({
      diet: [],
      cuisines: [],
    });
  });
  it("builds an encoded map search near the stop", () => {
    const url = mealSearchUrl("St Paul's Cathedral", ["halal", "chinese"]);
    expect(
      url.startsWith("https://www.google.com/maps/search/?api=1&query="),
    ).toBe(true);
    expect(decodeURIComponent(url.split("query=")[1])).toBe(
      "halal chinese restaurants near St Paul's Cathedral London",
    );
  });
});

describe("storyOf", () => {
  it("joins reasons, narration, needs and only Commons images", () => {
    const current = {
      status: "partial",
      result: {
        results: [
          {
            tool: "understand_trip",
            data: {
              needs: [
                { need: "Paris", status: "not_applied", detail: "London only" },
              ],
            },
          },
          {
            tool: "select_trip",
            data: {
              picks: [
                {
                  id: "a",
                  reason: "royal history",
                  image: {
                    thumb_url: "https://upload.wikimedia.org/a.jpg",
                    page_url: "https://commons.wikimedia.org/wiki/File:A.jpg",
                    author: "Jane",
                    licence: "CC BY-SA 4.0",
                    licence_url:
                      "https://creativecommons.org/licenses/by-sa/4.0",
                  },
                },
                {
                  id: "b",
                  reason: "x",
                  image: { thumb_url: "https://evil.example/b.jpg" },
                },
              ],
            },
          },
          {
            tool: "narrate_trip",
            data: {
              overview: "A royal day.",
              stops: [
                {
                  place_id: "a",
                  why: "You love royals.",
                  photo_tip: "Gate view.",
                },
              ],
              needs: [
                {
                  need: "Paris",
                  status: "not_applied",
                  detail: "London only",
                  note: "Plan Paris separately.",
                },
              ],
            },
          },
        ],
      },
    } as unknown as Run;
    const story = storyOf(current)!;
    expect(story.overview).toBe("A royal day.");
    expect(story.stops.a).toMatchObject({
      why: "You love royals.",
      photoTip: "Gate view.",
    });
    expect(story.stops.a.image?.author).toBe("Jane");
    expect(story.stops.b.image).toBeNull();
    expect(story.needs[0].note).toBe("Plan Paris separately.");
    expect(
      storyOf({
        status: "completed",
        result: { results: [] },
      } as unknown as Run),
    ).toBeNull();
  });
});
