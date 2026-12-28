import { defineConfig, devices } from "@playwright/test";

const executablePath = process.env.CHROME_PATH || undefined;

const baseURL = process.env.WALK_BASE_URL ?? "http://localhost:3000";

export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global.setup.ts",
  outputDir: "e2e/.results",
  workers: 1,
  fullyParallel: false,
  retries: 1,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: [
    ["list"],
    ["json", { outputFile: "e2e/.results/report.json" }],
    ["html", { outputFolder: "e2e/.report", open: "never" }],
  ],
  use: {
    baseURL,
    actionTimeout: 20_000,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    launchOptions: { executablePath },
  },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "walk",
      testMatch: /\.spec\.ts/,
      dependencies: ["setup"],
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: process.env.WALK_BASE_URL
    ? undefined
    : {
        command: "pnpm dev --port 3000",
        url: baseURL,
        reuseExistingServer: true,
        timeout: 60_000,
      },
});
