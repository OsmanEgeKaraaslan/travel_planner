import { test, expect } from "@playwright/test";

test("live AI waits for verification, sends proof separately and refreshes on retry", async ({
  page,
}, info) => {
  test.skip(
    info.project.name === "mobile",
    "Same API security flow is tested on desktop.",
  );
  await page.addInitScript(() => {
    let count = 0;
    window.turnstile = {
      render: (element, options) => {
        const button = document.createElement("button");
        button.textContent = "Complete synthetic security check";
        button.onclick = () => options.callback("synthetic-proof-" + ++count);
        element.appendChild(button);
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
        llm_provider: "gemini",
        llm_model: "gemini-2.5-flash",
        agent_runs: true,
        planning: true,
        tools: {},
        search_mode: "hybrid",
        turnstile: {
          required_for_live: true,
          site_key: "synthetic-public-key",
          action: "live_ai",
        },
      },
    }),
  );
  await page.route("**/api/v1/quota", (route) =>
    route.fulfill({
      json: { live_enabled: true, live_turn_limit: 3, live_turns_used: 0 },
    }),
  );
  // Every bootstrap response is synthetic: this check also runs in CI without
  // a backend/model/provider connection.
  await page.route("**/api/v1/sessions", (route) =>
    route.fulfill({ json: { csrf_token: "synthetic-csrf" } }),
  );
  await page.route("**/api/v1/conversations", (route) =>
    route.fulfill({ status: 201, json: { id: "synthetic-conversation" } }),
  );
  await page.route("**/api/v1/search/destinations", (route) =>
    route.fulfill({
      json: {
        kind: "destination",
        mode: "lexical_only",
        profile: null,
        warnings: [],
        evidence_tokens: 0,
        results: [
          {
            id: "synthetic-city",
            wikidata_id: "Q84",
            name: "Synthetic London",
            coverage: "planning_supported",
            evidence: [],
          },
        ],
      },
    }),
  );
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
  const keys: string[] = [],
    proofs: string[] = [];
  await page.route("**/api/v1/conversations/*/messages", (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    proofs.push(route.request().headers()["x-turnstile-token"]);
    expect(route.request().postData()!).not.toContain("synthetic-proof");
    return route.fulfill({ status: 403, json: { code: "TURNSTILE_FAILED" } });
  });
  await page.goto("/");
  await expect(page.getByLabel(/Use live AI.*Gemini 2.5 Flash/)).toBeVisible();
  await page.getByLabel(/Use live AI/).check();
  await page.getByLabel("Your cultural interests").fill("museum history");
  const send = page.getByRole("button", {
    name: "Search interests",
    exact: true,
  });
  await expect(send).toBeDisabled();
  await page
    .getByRole("button", { name: "Complete synthetic security check" })
    .click();
  await send.click();
  await expect(page.getByRole("alert")).toContainText("security check");
  const retry = page.getByRole("button", { name: "Retry the same request" });
  await expect(retry).toBeDisabled();
  await page
    .getByRole("button", { name: "Complete synthetic security check" })
    .click();
  await retry.click();
  await expect.poll(() => keys.length).toBe(2);
  expect(keys[0]).toBe(keys[1]);
  expect(proofs).toEqual(["synthetic-proof-1", "synthetic-proof-2"]);
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain(
    "synthetic-proof",
  );
});
