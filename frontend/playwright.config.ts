import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";

const windowsChrome = "C:/Program Files/Google/Chrome/Application/chrome.exe";
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45000,
  reporter: [
    ["list"],
    ["json", { outputFile: "../.local/phase6-browser-results.json" }],
  ],
  use: {
    baseURL: process.env.PHASE6_BASE_URL ?? "http://127.0.0.1:4173",
    headless: true,
    launchOptions: {
      executablePath:
        process.env.PHASE6_BROWSER ??
        (existsSync(windowsChrome) ? windowsChrome : undefined),
    },
    trace: "off",
    video: "off",
    screenshot: "off",
    serviceWorkers: "block",
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 1000 } } },
    {
      name: "mobile",
      use: {
        viewport: { width: 390, height: 844 },
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
  webServer: process.env.PHASE6_BASE_URL
    ? undefined
    : {
        command: "npm run preview",
        url: "http://127.0.0.1:4173",
        reuseExistingServer: true,
      },
});
