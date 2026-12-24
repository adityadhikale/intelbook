import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// The idle limit (PLAN.md §19.4, §26.4): a warning a minute before, then signed out. The
// browser's clock is moved, not the server's, whose own limit has its tests in the API.

const { users } = seed();

test("two idle hours sign you out, with a warning a minute before", async ({ page }) => {
  await page.clock.install();
  // The access token is made to last the whole test. Otherwise a jump of two hours starts a
  // refresh and at once runs into its 30-second timeout: the answer with the new token is lost,
  // the old one is refused, and the page is signed out by that, not by the idle limit.
  await page.route("**/api/v1/intelbook/auth/token", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.data.expiresAt = new Date(Date.now() + 24 * 3_600_000).toISOString();
    await route.fulfill({ response, json: body });
  });
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/auth/")) calls.push(r.url().split("/auth/")[1]);
  });
  await signIn(page, users.viewer);
  // Stopped, the clock moves only when told, not with the seconds the test itself takes.
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 5_000);
  const warning = page.getByRole("alertdialog", { name: "Are you still there?" });

  await page.clock.fastForward("01:58:30");
  await expect(warning).toBeHidden();
  await page.clock.fastForward(40_000);
  await expect(warning).toBeVisible();
  await expect(warning).toContainText("after 2 hours without activity");

  // "Stay signed in" starts the two hours again.
  // Pressed, not clicked: a click waits for animation frames, which the stopped clock holds back.
  const keptAlive = page.waitForResponse("**/auth/me");
  await warning.getByRole("button", { name: "Stay signed in" }).press("Enter");
  expect((await keptAlive).status()).toBe(200);
  await expect(warning).toBeHidden();
  await page.clock.fastForward("01:58:30");
  await expect(warning).toBeHidden();
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();
  // It can only come back if the two hours did start again.
  await page.clock.fastForward(40_000);
  await expect(warning).toBeVisible();

  await page.clock.fastForward("00:02:00");
  await page.clock.resume();
  await expect(page).toHaveURL(/\/login\?reason=expired/);
  await expect(page.getByText("Your session expired. Please sign in again.")).toBeVisible();
  expect(calls).toContain("logout");
  expect(calls).not.toContain("refresh"); // so it was the idle limit
  // The session itself has ended, not only the page.
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login/);
});
