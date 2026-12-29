import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import artifact from "../src/generated/demo.json" with { type: "json" };
const screenshotDirectory =
  process.env.PHASE6_SCREENSHOT_DIR ??
  `../.local/browser-screenshots/${Date.now()}`;
const baseSnapshot = artifact.scenarios.find(
  (s) => s.slug === "london-provisional-plan",
)!.result.snapshot!;
const edited = artifact.scenarios.find(
  (s) => s.slug === "london-narrow-edit",
)!.result;
const trip = {
  id: baseSnapshot.trip_id,
  revision: 1,
  snapshot: baseSnapshot,
  diff: null,
};

async function pane(
  page: Page,
  name: "Journey" | "Map" | "Discover",
  mobile: boolean,
) {
  if (mobile)
    await page
      .getByRole("group", { name: "Mobile workspace" })
      .getByRole("button", { name, exact: true })
      .click();
}
async function confirmEdit(page: Page, action: string) {
  await page
    .getByRole("dialog")
    .getByLabel(/I accept that this edit/)
    .check();
  await page
    .getByRole("button", { name: "Apply " + action, exact: true })
    .click();
}

test("real local discovery → proposal → save → narrow edit → reload", async ({
  page,
}, info) => {
  test.skip(
    info.project.name === "mobile",
    "Real-backend mutation flow is run once on desktop; responsive behavior uses network-independent fixtures.",
  );
  await page.route("https://**/*", (route) => route.abort());
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Go a little deeper." }),
  ).toBeVisible();
  await expect(page.locator(".place-card").first()).toBeVisible();
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.getByLabel("Your cultural interests").fill("museum history");
  await page
    .getByRole("button", { name: "Search catalogue", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "museum history", exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/Found \d+ source-backed matches/)).toBeVisible();
  await expect(page.getByRole("main")).toBeFocused();
  await page.getByRole("button", { name: "Read field notes" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(
    page.getByRole("dialog").getByText("Ticket availability", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("dialog").getByText("Unknown", { exact: true }).first(),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Plan these places" }).click();
  await page.getByLabel(/Allow estimated walking connections/).check();
  await page.getByRole("button", { name: "Build a London proposal" }).click();
  await expect(
    page.getByRole("region", { name: "Trip request" }),
  ).toContainText("Estimates allowed");
  await expect(
    page.getByRole("button", { name: "Save to this browser" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Save to this browser" }),
  ).toBeDisabled();
  await page.getByLabel(/I have reviewed and accept/).check();
  await page.getByRole("button", { name: "Save to this browser" }).click();
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  const secondDay = await page.locator("#day-panel").innerText();
  await page.getByRole("tab", { name: /Day 1/ }).click();
  await page
    .getByRole("button", { name: "Remove", exact: true })
    .first()
    .click();
  // Batch 2: preview is non-mutating, survives reload, and applies only after approval.
  await page
    .getByRole("button", { name: "Preview change before applying" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Review the exact change." }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Approve this exact change" }),
  ).toBeDisabled();
  const tripId = await page.evaluate(
    () => JSON.parse(localStorage.getItem("fieldtrip:ids:v1")!).trip,
  );
  expect(
    (await (await page.request.get(`/api/v1/itineraries/${tripId}`)).json())
      .revision,
  ).toBe(1);
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Review the exact change." }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Reject this change" }).click();
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  expect(await page.locator("#day-panel").innerText()).toBe(secondDay);
  await page.getByRole("tab", { name: /Day 1/ }).click();
  const firstVisit = await page
    .locator("#day-panel .visit-title")
    .first()
    .innerText();
  await page
    .getByLabel("Your cultural interests")
    .fill(`Please remove ${firstVisit}`);
  await page.getByRole("button", { name: "Review itinerary edit" }).click();
  await page
    .getByLabel(
      "I accept the unverified facts and estimates in this reviewed change.",
    )
    .check();
  await page.screenshot({ path: `${screenshotDirectory}/batch2-review.png` });
  await page.getByRole("button", { name: "Approve this exact change" }).click();
  await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  expect(await page.locator("#day-panel").innerText()).toBe(secondDay);
  await page.reload();
  await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  expect(await page.locator("#day-panel").innerText()).toBe(secondDay);
  expect(
    await page.evaluate(
      () => JSON.parse(localStorage.getItem("fieldtrip:ids:v1")!).review,
    ),
  ).toBeUndefined();
  expect(
    await page.evaluate(() => localStorage.getItem("fieldtrip:ids:v1")),
  ).not.toContain("csrf");
});

test("static demo and edit playback work with every API request blocked", async ({
  page,
}, info) => {
  let apiCalls = 0;
  await page.route("**/api/**", (route) => {
    apiCalls++;
    return route.abort();
  });
  await page.route("https://**/*", (route) => route.abort());
  await page.goto("/?demo=1");
  await expect(
    page.getByRole("heading", { name: "London, at your pace." }),
  ).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  const before = await page.locator("#day-panel").innerText();
  await page.getByRole("tab", { name: /Day 1/ }).click();
  await page.getByRole("button", { name: "Play saved edit" }).click();
  await expect(
    page.getByRole("button", { name: "Review changes" }),
  ).toBeVisible();
  await page.getByRole("tab", { name: /Day 2/ }).click();
  expect(await page.locator("#day-panel").innerText()).toBe(before);
  await page.getByRole("tab", { name: /Day 1/ }).click();
  expect(apiCalls).toBe(0);
  await page.getByRole("button", { name: "Review changes" }).click();
  const removed = baseSnapshot.days
    .flatMap((d) => d.items)
    .find((i) => i.id === edited.diff!.removed_item_ids[0])!;
  await expect(
    page.getByRole("dialog").getByText(removed.name, { exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", { name: "Show an infeasible request" })
    .click();
  await expect(
    page.getByText("Constraints conflict", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("status").filter({ hasText: "zero-metre" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Reset example" }).click();
  await expect(
    page.getByRole("button", { name: "Play saved edit" }),
  ).toBeVisible();
  expect(apiCalls).toBe(0);
  const a11y = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(a11y.violations).toEqual([]);
  await page.screenshot({
    path: `../docs/evaluation/phase6-${info.project.name}-plan.png`,
    fullPage: true,
  });
  await pane(page, "Map", info.project.name === "mobile");
  await expect(
    page.getByText("Straight connectors are estimates, not street routes."),
  ).toBeVisible();
  await expect(page.locator(".leaflet-control-attribution")).toBeVisible();
  await expect(
    page.locator(".leaflet-overlay-pane path[stroke-dasharray]").first(),
  ).toBeAttached();
  await page.screenshot({
    path: `${screenshotDirectory}/phase6-${info.project.name}-map.png`,
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("map selection, source drawer focus and mobile keyboard/list alternative", async ({
  page,
}, info) => {
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/?demo=1");
  const first = baseSnapshot.days[0].items.find((i) => i.kind === "visit")!;
  const title = page.getByRole("button", { name: first.name, exact: true });
  await title.click();
  await expect(title).toHaveAttribute("aria-pressed", "true");
  await pane(page, "Map", info.project.name === "mobile");
  await expect(page.locator(".map-pin.is-selected")).toHaveCount(1);
  await expect(page.locator(".map-pin.is-selected")).toBeInViewport();
  await page
    .getByRole("button", { name: "Open field notes", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Tab");
  expect(
    await page.evaluate(() => !!document.activeElement?.closest("dialog")),
  ).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Open field notes", exact: true }),
  ).toBeFocused();
});

test("tile outage keeps attribution and a functioning list", async ({
  page,
}, info) => {
  await page.route("**/api/**", (route) => route.abort());
  await page.route("https://tile.openstreetmap.org/**", (route) =>
    route.abort(),
  );
  await page.goto("/?demo=1");
  await pane(page, "Map", info.project.name === "mobile");
  await page.getByRole("button", { name: "Load street map" }).click();
  await expect(page.getByText(/Street tiles unavailable/)).toBeVisible();
  await expect(page.locator(".leaflet-control-attribution")).toContainText(
    "OpenStreetMap contributors",
  );
  await pane(page, "Journey", info.project.name === "mobile");
  await expect(page.getByRole("tab", { name: /Day 1/ })).toBeVisible();
});

test("server outage and invalid session both offer the static demo", async ({
  page,
}, info) => {
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/");
  await pane(page, "Journey", info.project.name === "mobile");
  await page.getByRole("button", { name: "Open offline demo" }).click();
  await expect(
    page.getByRole("button", { name: "Play saved edit" }),
  ).toBeVisible();
  await page.unroute("**/api/**");
  await page.route("**/api/v1/sessions", (route) =>
    route.fulfill({ status: 401, json: { code: "UNAUTHENTICATED" } }),
  );
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("session");
});

test("optimistic conflict preserves the displayed version until explicit reload", async ({
  page,
}, info) => {
  await page.addInitScript(
    (id) =>
      localStorage.setItem("fieldtrip:ids:v1", JSON.stringify({ trip: id })),
    trip.id,
  );
  let latest = false;
  await page.route("**/api/v1/itineraries/**", (route) =>
    route.fulfill(
      route.request().method() === "POST"
        ? { status: 409, json: { code: "REVISION_CONFLICT" } }
        : {
            json: latest
              ? {
                  ...trip,
                  revision: 2,
                  snapshot: edited.snapshot,
                  diff: edited.diff,
                }
              : trip,
          },
    ),
  );
  await page.goto("/");
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Remove", exact: true }).first(),
  ).toBeEnabled();
  const previous = await page.locator("#day-panel").innerText();
  await page
    .getByRole("button", { name: "Remove", exact: true })
    .first()
    .click();
  await confirmEdit(page, "remove");
  await expect(page.getByRole("alert")).toContainText("another tab");
  expect(await page.locator("#day-panel").innerText()).toBe(previous);
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();
  latest = true;
  await page.getByRole("button", { name: "Load latest revision" }).click();
  await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
  if (info.project.name === "mobile")
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
});

test("provider denial retries the same request key and never silently falls back", async ({
  page,
}, info) => {
  test.skip(
    info.project.name === "mobile",
    "Provider transport contract is viewport independent.",
  );
  await page.addInitScript(() => {
    let proofs = 0;
    window.turnstile = {
      render: (_element, options) => {
        queueMicrotask(() => options.callback("synthetic-proof-" + ++proofs));
        return "synthetic-widget";
      },
      remove: () => {},
      reset: () => {},
    };
  });
  await page.route("**/api/v1/capabilities", (route) =>
    route.fulfill({
      json: {
        phase: 6,
        live_ai: true,
        turnstile: {
          required_for_live: true,
          site_key: "synthetic-public-key",
          action: "live_ai",
        },
        planning: true,
        agent_runs: true,
        tools: {},
        search_mode: "hybrid",
      },
    }),
  );
  await page.route("**/api/v1/quota", (route) =>
    route.fulfill({
      json: {
        live_enabled: true,
        live_turn_limit: 3,
        live_turns_used: 0,
        budgets: [],
      },
    }),
  );
  const keys: string[] = [];
  await page.route("**/api/v1/conversations/*/messages", (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    expect(route.request().headers()["x-turnstile-token"]).toMatch(
      /^synthetic-proof-/,
    );
    expect(route.request().postDataJSON().mode).toBe("live");
    return route.fulfill({ status: 503, json: { code: "PROVIDER_DENIED" } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Plan with AI" }).click();
  await page.getByLabel("Describe your trip").fill("museum history");
  await page.getByRole("button", { name: "Plan my trip", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("unavailable");
  await page.getByRole("button", { name: "Retry the same request" }).click();
  await expect.poll(() => keys.length).toBe(2);
  expect(keys[0]).toBe(keys[1]);
});

test("quota and empty-result states stay explicit", async ({ page }, info) => {
  await page.route("**/api/v1/search/places", (route) =>
    route.fulfill({
      json: {
        kind: "place",
        mode: "lexical_only",
        profile: null,
        results: [],
        warnings: [],
        evidence_tokens: 0,
      },
    }),
  );
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "No supported matches yet." }),
  ).toBeVisible();
  await page.route("**/api/v1/itinerary-proposals", (route) =>
    route.fulfill({ status: 429, json: { code: "PROPOSAL_LIMIT" } }),
  );
  await page.getByRole("button", { name: "Plan these places" }).click();
  await page.getByRole("button", { name: "Build a London proposal" }).click();
  await expect(page.getByRole("alert").first()).toContainText("limit");
  await page.keyboard.press("Escape");
  if (info.project.name === "mobile") await pane(page, "Journey", true);
});

test("queued/running request can be cancelled without a repeated submission", async ({
  page,
}, info) => {
  const mobile = info.project.name === "mobile";
  const id = "00000000-0000-0000-0000-000000006006";
  let cancelled = false;
  let submissions = 0;
  await page.route("**/api/v1/conversations/*/messages", (route) => {
    submissions++;
    return route.fulfill({
      status: 202,
      json: {
        run_id: id,
        status_url: "/api/v1/runs/" + id,
        events_url: "/api/v1/runs/" + id + "/events",
        replayed: false,
      },
    });
  });
  await page.route("**/api/v1/runs/" + id, (route) =>
    route.fulfill({
      json: {
        id,
        conversation_id: id,
        mode: "local",
        status: cancelled ? "cancelled" : "running",
        cancel_requested: cancelled,
        created_at: new Date().toISOString(),
        deadline: new Date(Date.now() + 90000).toISOString(),
        finished_at: cancelled ? new Date().toISOString() : null,
        result: cancelled ? { status: "cancelled" } : null,
      },
    }),
  );
  await page.route("**/api/v1/runs/" + id + "/cancel", (route) => {
    cancelled = true;
    return route.fulfill({
      status: 202,
      json: { id, status: "running", cancel_requested: true },
    });
  });
  await page.goto("/");
  await pane(page, "Discover", mobile);
  await page.getByLabel("Your cultural interests").fill("architecture");
  await page
    .getByRole("button", { name: "Search catalogue", exact: true })
    .click();
  await expect(page.locator(".run-progress").getByRole("status")).toBeVisible();
  await pane(page, "Map", mobile);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Request cancelled" }),
  ).toBeVisible();
  await expect(
    mobile
      ? page
          .getByRole("group", { name: "Mobile workspace" })
          .getByRole("button", { name: "Map", exact: true })
      : page.getByRole("main"),
  ).toBeFocused();
  expect(submissions).toBe(1);
});

test("320px reflow, keyboard day navigation and reduced motion", async ({
  page,
}, info) => {
  test.skip(
    info.project.name === "mobile",
    "Dedicated 320px viewport case runs once.",
  );
  await page.setViewportSize({ width: 320, height: 740 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/?demo=1");
  const first = page.getByRole("tab", { name: /Day 1/ });
  await first.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: /Day 2/ })).toBeFocused();
  await expect(page.getByRole("tab", { name: /Day 2/ })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await page.keyboard.press("Home");
  await expect(first).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  const duration = await page
    .getByRole("button", { name: "Play saved edit" })
    .evaluate((element) => getComputedStyle(element).transitionDuration);
  expect(duration).toBe("0s");
  await page.getByRole("button", { name: "Assumptions & checks" }).click();
  await expect(page.getByRole("dialog")).toBeInViewport();
  expect(
    await page
      .getByRole("dialog")
      .evaluate((element) => element.scrollWidth <= element.clientWidth),
  ).toBe(true);
});
