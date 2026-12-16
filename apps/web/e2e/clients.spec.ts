import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Clients against the real API (PLAN.md v1.6 M2, §15 screens 4 and 5). Synthetic data only.

const { run, users } = seed();
// The seeded Analyst is deactivated by auth.spec.ts, so the Admin creates (same permission).
const { admin, viewer } = users;

const mainNav = (page: Page) => page.getByRole("navigation", { name: "Main" });

test("an Admin creates a client in two business lines and finds it again", async ({ page }) => {
  const name = `Dummy Family ${run}`;
  await signIn(page, admin);
  await mainNav(page).getByRole("link", { name: "Clients" }).click();
  await expect(page.getByRole("heading", { name: "Clients" })).toBeVisible();

  // An empty list also offers "New client" in its empty state; the header button comes first.
  await page.getByRole("button", { name: "New client" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Client name").fill(name);
  await dialog.getByRole("checkbox", { name: "PMS", exact: true }).check();
  await dialog.getByRole("combobox", { name: "PMS category" }).click();
  await page.getByRole("option", { name: "NRI" }).click();
  await dialog.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await dialog.getByRole("button", { name: "Create client" }).click();

  await expect(page).toHaveURL(/\/clients\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name })).toBeVisible();
  const code = (await page.getByRole("main").getByText(/^CCL-\d{6}$/).textContent())!;
  await expect(page.getByText("PMS · NRI")).toBeVisible();
  await expect(page.getByText(/^No holders yet\./)).toBeVisible();

  await page.getByRole("link", { name: "Clients" }).first().click();
  await page.getByRole("searchbox", { name: "Search clients" }).fill(code);
  const row = page.getByRole("row").filter({ hasText: code });
  await expect(row).toHaveCount(1);
  await expect(row.getByRole("link", { name })).toBeVisible();
});

test("a Viewer sees clients but cannot create one", async ({ page }) => {
  await signIn(page, viewer);
  await mainNav(page).getByRole("link", { name: "Clients" }).click();
  await expect(page.getByRole("heading", { name: "Clients" })).toBeVisible();
  await expect(page.getByRole("button", { name: "New client" })).toHaveCount(0);
});
