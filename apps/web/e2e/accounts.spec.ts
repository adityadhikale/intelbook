import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Accounts against the real API (PLAN.md M2, §15 screens 5 to 7). Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin adds a holder and an account, and finds the account on its pages", async ({ page }) => {
  const name = `Dummy Accounts ${run}`;
  await signIn(page, admin);
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const newClient = page.getByRole("dialog");
  await newClient.getByLabel("Client name").fill(name);
  await newClient.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await newClient.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  // An account sits under a holder, so it cannot be added before one exists.
  await expect(page.getByRole("button", { name: "Add account" })).toBeDisabled();
  await page.getByRole("button", { name: "Add holder" }).click();
  const holder = page.getByRole("dialog");
  await holder.getByLabel("Holder Code").fill("rishi");
  await holder.getByLabel("Holder name").fill("Rishi Dummy");
  await holder.getByRole("button", { name: "Add holder" }).click();
  await expect(holder).toBeHidden();

  await expect(page.getByRole("button", { name: "Add account" })).toBeEnabled();
  await page.getByRole("button", { name: "Add account" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Account Code").fill("rishi-dmt-zer");
  await dialog.getByRole("combobox", { name: "Holder" }).click();
  await page.getByRole("option", { name: /RISHI/ }).click();
  await dialog.getByLabel("Provider").fill("Zerodha");
  await dialog.getByLabel("External Ref (optional)").fill("IN30123456789012");
  await dialog.getByRole("button", { name: "Add account" }).click();
  await expect(dialog).toBeHidden();

  const row = page.getByRole("row").filter({ hasText: "RISHI-DMT-ZER" });
  await expect(row.getByText("Zerodha")).toBeVisible();

  await row.getByRole("link", { name: "RISHI-DMT-ZER" }).click();
  await expect(page).toHaveURL(/\/clients\/[0-9a-f-]{36}\/accounts\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("RISHI-DMT-ZER");
  await expect(page.getByText("IN30123456789012")).toBeVisible(); // an Admin sees it whole

  // The holder's page lists its accounts too.
  await page.getByRole("link", { name: /RISHI · Rishi Dummy/ }).click();
  await expect(page.getByRole("link", { name: "RISHI-DMT-ZER" })).toBeVisible();
});
