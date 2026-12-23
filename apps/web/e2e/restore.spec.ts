import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Admin → Restore against the real API (PLAN.md M11, §22.5). Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin removes an alias and brings it back from Restore", async ({ page }) => {
  const name = `Dummy Restore ${run}`;
  const alias = `dummy rst ${run}`;
  await signIn(page, admin);
  await page.goto("/instruments");
  await page.getByRole("button", { name: "Add instrument" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByRole("button", { name: "Add instrument" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  const instrument = page.url();
  const aliases = page.getByRole("region", { name: "Aliases" });
  await page.getByLabel("New alias").fill(alias);
  await page.getByRole("button", { name: "Add alias" }).click();
  await expect(aliases.getByText(alias)).toBeVisible();
  await page.getByRole("button", { name: `Remove alias ${alias}` }).click();
  await expect(aliases.getByText(alias)).toBeHidden();

  await page.getByRole("link", { name: "Restore" }).click();
  await expect(page.getByRole("heading", { name: "Restore" })).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: alias });
  await row.getByRole("button", { name: /^Restore/ }).click();
  const confirm = page.getByRole("alertdialog");
  await confirm.getByLabel("Reason").fill("Removed by mistake");
  await confirm.getByRole("button", { name: "Restore" }).click();
  await expect(confirm).toBeHidden();
  await expect(row).toHaveCount(0);

  await page.goto(instrument);
  await expect(aliases.getByText(alias)).toBeVisible();
});
