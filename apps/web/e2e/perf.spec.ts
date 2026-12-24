import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Page load of the client overview (PLAN.md §25.1: LCP under 2 s with cached assets), on made-up
// data of the Phase 1 size. A measurement, not part of the normal run (PowerShell):
//   $env:IB_E2E_PERF = "1"; pnpm e2e perf; Remove-Item Env:IB_E2E_PERF

test.skip(!process.env.IB_E2E_PERF, "only when asked for");

const LOADS = 7;

test("the client overview is painted in under 2 seconds", async ({ page }) => {
  await signIn(page, seed().users.viewer);
  await page.goto("/clients");
  // About 1,000 holdings in 15 accounts.
  await page.getByRole("link", { name: "Speed Family 05" }).first().click();
  await expect(page.getByRole("heading", { name: "Speed Family 05" })).toBeVisible();

  const paints: number[] = [];
  for (let n = 0; n < LOADS; n++) {
    await page.reload();
    await expect(page.getByRole("heading", { name: "Speed Family 05" })).toBeVisible();
    await page.waitForLoadState("networkidle"); // the largest part may be painted last
    paints.push(
      await page.evaluate(
        () =>
          new Promise<number>((resolve) => {
            new PerformanceObserver((list) => resolve(list.getEntries().at(-1)!.startTime)).observe({
              type: "largest-contentful-paint",
              buffered: true,
            });
          }),
      ),
    );
  }
  paints.sort((a, b) => a - b);
  console.log(`Client overview, largest paint of ${LOADS} loads: ${paints.map((p) => Math.round(p)).join(", ")} ms`);
  expect(paints.at(-1)!).toBeLessThan(2_000);
});
