import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Holders against the real API (PLAN.md M2, §15 screen 7, §22.4). Synthetic data only: the
// PAN is made up and only follows the format.

const { run, users } = seed();
const { admin } = users;
const PAN = "ABCPE1234F";

test("an Admin adds a holder with a PAN, sees it masked, and reveals it", async ({ page }) => {
  const name = `Dummy Holders ${run}`;
  await signIn(page, admin);
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const newClient = page.getByRole("dialog");
  await newClient.getByLabel("Client name").fill(name);
  await newClient.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await newClient.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  await page.getByRole("button", { name: "Add holder" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Holder Code").fill("rishi");
  await dialog.getByLabel("Holder name").fill("Rishi Dummy");
  await dialog.getByLabel("Relation (optional)").fill("Self");
  await dialog.getByLabel("PAN (optional)").fill(PAN.toLowerCase());
  await dialog.getByRole("button", { name: "Add holder" }).click();
  await expect(dialog).toBeHidden();

  const row = page.getByRole("row").filter({ hasText: "RISHI" });
  await expect(row.getByText("XXXXXX234F")).toBeVisible();
  await expect(page.getByText(PAN)).toHaveCount(0);

  await row.getByRole("link", { name: "Rishi Dummy" }).click();
  await expect(page).toHaveURL(/\/clients\/[0-9a-f-]{36}\/holders\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("RISHI");
  await page.getByRole("button", { name: "Reveal" }).click();
  await expect(page.getByText(PAN)).toBeVisible();
  await page.getByRole("button", { name: "Hide" }).click();
  await expect(page.getByText(PAN)).toHaveCount(0);
});
