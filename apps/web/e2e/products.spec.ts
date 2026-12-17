import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Products, client investments and fee terms against the real API (PLAN.md M8, §15 screens 6
// and 8). Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin adds a product with fee terms, then invests an account in it", async ({ page }) => {
  const product = `Dummy Fund ${run}`;
  await signIn(page, admin);

  // The agreed products are already there; an Admin adds another.
  await page.goto("/products");
  await expect(page.getByRole("link", { name: "CREST Value Fund" })).toBeVisible();
  await page.getByRole("button", { name: "Add product" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Product name").fill(product);
  await dialog.getByRole("button", { name: "Add product" }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole("link", { name: product }).click();
  await expect(page.getByRole("heading", { name: product })).toBeVisible();

  // Default fee terms: a new row closes the one before it.
  for (const [pct, from] of [["2", "2025-04-01"], ["1.5", "2026-04-01"]]) {
    await page.getByRole("button", { name: "New terms" }).click();
    const fees = page.getByRole("dialog");
    await fees.getByLabel("Management fee % (optional)").fill(pct);
    await fees.getByLabel("Effective from").fill(from);
    await fees.getByRole("button", { name: "Save terms" }).click();
    await expect(fees).toBeHidden();
  }
  await expect(page.getByRole("row").filter({ hasText: "1.5%" }).getByText("Current")).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: "01-Apr-2026" }).filter({ hasText: "2%" })).toBeVisible();

  // A PMS account needs its product.
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const newClient = page.getByRole("dialog");
  await newClient.getByLabel("Client name").fill(`Dummy Products ${run}`);
  await newClient.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await newClient.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: `Dummy Products ${run}` })).toBeVisible();
  await page.getByRole("button", { name: "Add holder" }).click();
  const holder = page.getByRole("dialog");
  await holder.getByLabel("Holder Code").fill("shah");
  await holder.getByLabel("Holder name").fill("Test Holder");
  await holder.getByRole("button", { name: "Add holder" }).click();
  await expect(holder).toBeHidden();

  await page.getByRole("button", { name: "Add account" }).click();
  const account = page.getByRole("dialog");
  await account.getByLabel("Account Code").fill("shah-pms");
  await account.getByRole("combobox", { name: "Holder" }).click();
  await page.getByRole("option", { name: /SHAH/ }).click();
  await account.getByRole("combobox", { name: "Account type" }).click();
  await page.getByRole("option", { name: "PMS", exact: true }).click();
  await account.getByLabel("Provider").fill("Dummy PMS");
  await account.getByRole("button", { name: "Add account" }).click();
  await expect(account.getByText("Choose the PMS product.")).toBeVisible();
  await account.getByRole("combobox", { name: /Product/ }).click();
  await page.getByRole("option", { name: product }).click();
  await account.getByRole("button", { name: "Add account" }).click();
  await expect(account).toBeHidden();

  await page.getByRole("link", { name: "SHAH-PMS" }).click();
  await expect(page.getByRole("link", { name: product }).first()).toBeVisible();

  // The account's investment in the product, and terms of its own.
  await page.getByRole("button", { name: "Add investment" }).click();
  const investment = page.getByRole("dialog");
  await investment.getByRole("combobox", { name: "Product" }).click();
  await page.getByRole("option", { name: product }).click();
  await investment.getByLabel("Start date").fill("2025-04-01");
  await investment.getByLabel("Committed amount (optional)").fill("2500000");
  await investment.getByRole("button", { name: "Add investment" }).click();
  await expect(investment).toBeHidden();
  await expect(page.getByRole("row").filter({ hasText: product }).getByText("25,00,000")).toBeVisible();

  await page.getByRole("button", { name: "New terms" }).click();
  const terms = page.getByRole("dialog");
  await terms.getByLabel("Management fee % (optional)").fill("1");
  await terms.getByLabel("Effective from").fill("2025-04-01");
  await terms.getByRole("button", { name: "Save terms" }).click();
  await expect(terms).toBeHidden();
  await expect(page.getByRole("region", { name: "Fee terms" }).getByText("Current")).toBeVisible();
});
