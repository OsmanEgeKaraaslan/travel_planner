import { test, expect } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    return url.hostname === "localhost" ? route.continue() : route.abort();
  });
});

test("HTTPS restricted-role discovery, save, review, edit and reload", async ({
  page,
}) => {
  const violations: string[] = [];
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      /content security policy/i.test(message.text())
    )
      violations.push(message.text());
  });
  await page.goto("/");
  await expect(page.locator(".place-card").first()).toBeVisible();
  await page.getByLabel("Your cultural interests").fill("museum history");
  await page
    .getByRole("button", { name: "Search catalogue", exact: true })
    .click();
  await expect(page.getByText(/Found \d+ source-backed matches/)).toBeVisible();
  await page.getByRole("button", { name: "Plan your days" }).click();
  await page.getByLabel(/Allow estimated walking connections/).check();
  await page.getByRole("button", { name: "Build a London proposal" }).click();
  await page.getByLabel(/I have reviewed and accept/).check();
  await page.getByRole("button", { name: "Save to this browser" }).click();
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();
  await page
    .getByRole("button", { name: "Remove", exact: true })
    .first()
    .click();
  await page
    .getByRole("button", { name: "Preview change before applying" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Review the exact change." }),
  ).toBeVisible();
  await page.reload();
  await page
    .getByLabel(
      "I accept the unverified facts and estimates in this reviewed change.",
    )
    .check();
  await page.getByRole("button", { name: "Approve this exact change" }).click();
  await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
  const cookies = await page.context().cookies();
  const session = cookies.find((cookie) => cookie.name === "travel_session");
  expect(session?.secure).toBe(true);
  expect(session?.httpOnly).toBe(true);
  expect(session?.sameSite).toBe("Lax");
  expect(violations).toEqual([]);
  await page.screenshot({ path: "../docs/evaluation/batch5-https.png" });
  await page
    .context()
    .storageState({ path: "../.local/batch5-restart-state.json" });
});

test("HTTPS static demo works with the API blocked", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/**", (route) => {
    calls++;
    return route.abort();
  });
  await page.goto("/?demo=1");
  await expect(
    page.getByRole("heading", { name: "London, at your pace." }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Play saved edit" }).click();
  await expect(
    page.getByRole("button", { name: "Review changes" }),
  ).toBeVisible();
  expect(calls).toBe(0);
});

test("legal pages load without the API and Delete my data revokes the session", async ({
  page,
}) => {
  const violations: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") violations.push(message.text());
  });
  for (const [path, heading] of [
    ["/privacy", "Privacy notice"],
    ["/terms", "Terms of use"],
    ["/credits", "Data sources and credits"],
  ]) {
    const apiCalls: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.startsWith("/api/"))
        apiCalls.push(request.url());
    });
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
    expect(apiCalls).toEqual([]);
  }

  await page.goto("/");
  await page.getByRole("button", { name: "Plan your days" }).click();
  await page.getByLabel(/Allow estimated walking connections/).check();
  await page.getByRole("button", { name: "Build a London proposal" }).click();
  await page.getByLabel(/I have reviewed and accept/).check();
  await page.getByRole("button", { name: "Save to this browser" }).click();
  await expect(page.getByText("Revision 1", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Delete my data" }).click();
  await page.getByRole("button", { name: "Yes, delete" }).click();
  await expect(page.getByRole("status")).toContainText("Session deleted");
  expect(
    await page.evaluate(() => localStorage.getItem("fieldtrip:ids:v1")),
  ).toBeNull();
  await page.reload();
  await expect(page.locator(".place-card").first()).toBeVisible();
  await expect(page.getByText("Revision 1", { exact: true })).toHaveCount(0);
  expect(violations).toEqual([]);
});

test("saved owner session and revision survive a real API restart", async ({
  browser,
}) => {
  test.skip(
    process.env.BATCH5_RESTART_VERIFY !== "1",
    "Run after the separate rehearsal API restart stage.",
  );
  const context = await browser.newContext({
    baseURL: "https://localhost:18443",
    ignoreHTTPSErrors: true,
    storageState: "../.local/batch5-restart-state.json",
  });
  try {
    const page = await context.newPage();
    await page.route("**/*", (route) =>
      new URL(route.request().url()).hostname === "localhost"
        ? route.continue()
        : route.abort(),
    );
    await page.goto("/");
    await expect(page.getByText("Revision 2", { exact: true })).toBeVisible();
    await expect(page.locator("#day-panel")).toBeVisible();
  } finally {
    await context.close();
  }
});
