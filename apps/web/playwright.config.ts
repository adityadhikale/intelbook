import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.IB_WEB_PORT ?? 3000);

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `pnpm exec next dev -p ${port} -H 127.0.0.1`,
    url: `http://127.0.0.1:${port}/dashboard`,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});
