import { randomBytes } from "node:crypto";
import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

// The end-to-end run starts its own API and web servers, on ports apart from a developer's
// (3000 and 8000). The API rebuilds and seeds the test database (IB_TEST_DATABASE_* in
// apps/api/.env, or the CI service container), so it is never reused between runs.
const webPort = Number(process.env.IB_E2E_WEB_PORT ?? 3100);
const apiPort = Number(process.env.IB_E2E_API_PORT ?? 8100);
const webOrigin = `http://127.0.0.1:${webPort}`;
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const STATE_DIR = path.join(__dirname, "e2e", ".state"); // also in e2e/support/state.ts
// As in staging and prod, the API refuses requests that do not come through the web server.
const proxySecret = randomBytes(32).toString("hex");

export default defineConfig({
  testDir: "./e2e",
  // The tests share one seeded database and one clock for MFA codes: one at a time.
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  // No retries: the tests change the seeded database, so a retry would start from a different state.
  retries: 0,
  reporter: process.env.CI ? "github" : "list",
  timeout: 120_000, // a second sign-in can wait up to 30 s for a fresh MFA code
  expect: { timeout: 15_000 },
  use: {
    baseURL: webOrigin,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run python -m tests.e2e_server --port ${apiPort} --web-origin ${webOrigin} --state "${STATE_DIR}"`,
      cwd: path.join(__dirname, "..", "api"),
      env: { IB_PROXY_SECRET: proxySecret },
      url: `${apiOrigin}/api/v1/intelbook/health`,
      reuseExistingServer: false,
      timeout: 180_000,
      stdout: "ignore",
      stderr: "pipe",
    },
    {
      // A production build, as deployed: no compile pauses mid-test, and the real CSP.
      command: `pnpm exec next build && pnpm exec next start -p ${webPort} -H 127.0.0.1`,
      url: `${webOrigin}/login`,
      env: { IB_API_ORIGIN: apiOrigin, IB_NEXT_DIST_DIR: ".next-e2e", IB_PROXY_SECRET: proxySecret },
      // Never reused: another server on this port could be sending /api to a different API.
      reuseExistingServer: false,
      timeout: 300_000,
    },
  ],
});
