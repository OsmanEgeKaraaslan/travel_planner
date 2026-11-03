import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e-release",
  workers: 1,
  timeout: 90000,
  reporter: [
    ["list"],
    ["json", { outputFile: "../.local/batch5-browser-results.json" }],
  ],
  use: {
    baseURL: "https://localhost:18443",
    // Only this isolated localhost rehearsal trusts the temporary internal CA.
    ignoreHTTPSErrors: true,
    headless: true,
    viewport: { width: 1440, height: 1000 },
    launchOptions: {
      executablePath:
        process.env.PHASE6_BROWSER ??
        "C:/Program Files/Google/Chrome/Application/chrome.exe",
    },
    serviceWorkers: "block",
  },
});
