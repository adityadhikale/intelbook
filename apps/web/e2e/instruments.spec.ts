import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// The instrument master against the real API (PLAN.md M6, §15 screen 9). Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin adds an instrument, verifies it, adds an alias and finds it again", async ({ page }) => {
  const name = `Dummy Industries ${run}`;
  await signIn(page, admin);
  await page.goto("/instruments");
  await page.getByRole("button", { name: "Add instrument" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByRole("combobox", { name: "Status" }).click();
  await page.getByRole("option", { name: "Unverified" }).click();
  await dialog.getByLabel("NSE symbol (optional)").fill(`DUM${run}`.slice(0, 10));
  await dialog.getByRole("button", { name: "Add instrument" }).click();

  // The new instrument opens; it waits for an Admin to verify it.
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByText("Unverified")).toBeVisible();
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("button", { name: "Verify" })).toBeHidden();
  await expect(page.getByText("Active", { exact: true })).toBeVisible();

  await page.getByLabel("New alias").fill(`Dummy Ind ${run}`);
  await page.getByRole("button", { name: "Add alias" }).click();
  await expect(page.getByRole("region", { name: "Aliases" }).getByText(`dummy ind ${run}`)).toBeVisible();

  // Searching by the alias finds the instrument.
  await page.goto("/instruments");
  await page.getByLabel("Search instruments").fill(`dummy ind ${run}`);
  await expect(page.getByRole("link", { name })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Instruments");
});
