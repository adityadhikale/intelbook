import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// The idle limit (PLAN.md §19.4, §26.4): a warning a minute before, then signed out. The
// browser's clock is moved, not the server's, whose own limit has its tests in the API.

const { users } = seed();

test("two idle hours sign you out, with a warning a minute before", async ({ page }) => {
  await page.clock.install();
  await signIn(page, users.viewer);
  const warning = page.getByRole("alertdialog", { name: "Are you still there?" });

  await page.clock.runFor("01:58:30");
  await expect(warning).toBeHidden();
  await page.clock.runFor(45_000);
  await expect(warning).toBeVisible();
  await expect(warning).toContainText("after 2 hours without activity");

  // "Stay signed in" starts the two hours again.
  // Pressed, not clicked: a click waits for animation frames, which the moved clock holds back.
  await warning.getByRole("button", { name: "Stay signed in" }).press("Enter");
  await expect(warning).toBeHidden();
  await page.clock.runFor("01:58:30");
  await expect(warning).toBeHidden();
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();

  await page.clock.runFor("00:02:00");
  await expect(page).toHaveURL(/\/login\?reason=expired/);
  await expect(page.getByText("Your session expired. Please sign in again.")).toBeVisible();
  // The session itself has ended, not only the page.
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login/);
});
