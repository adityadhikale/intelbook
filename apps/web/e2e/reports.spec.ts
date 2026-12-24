import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// A client report from request to downloaded file, with the real worker (PLAN.md M10,
// Journey 5). Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin generates a client's PDF report, downloads it and finds it in Reports", async ({ page }, testInfo) => {
  const name = `Dummy Reports ${run}`;
  const instrument = `Dummy Reported ${run}`;
  await signIn(page, admin);

  // A client with one holding.
  await page.goto("/instruments");
  await page.getByRole("button", { name: "Add instrument" }).click();
  const added = page.getByRole("dialog");
  await added.getByLabel("Name", { exact: true }).fill(instrument);
  await added.getByRole("button", { name: "Add instrument" }).click();
  await expect(page.getByRole("heading", { name: instrument })).toBeVisible();

  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const newClient = page.getByRole("dialog");
  await newClient.getByLabel("Client name").fill(name);
  await newClient.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await newClient.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  const clientUrl = page.url();

  await page.getByRole("button", { name: "Add holder" }).click();
  const holder = page.getByRole("dialog");
  await holder.getByLabel("Holder Code").fill("shah");
  await holder.getByLabel("Holder name").fill("Test Holder");
  await holder.getByRole("button", { name: "Add holder" }).click();
  await expect(holder).toBeHidden();
  await page.getByRole("button", { name: "Add account" }).click();
  const account = page.getByRole("dialog");
  await account.getByLabel("Account Code").fill("shah-demat");
  await account.getByRole("combobox", { name: "Holder" }).click();
  await page.getByRole("option", { name: /SHAH/ }).click();
  await account.getByLabel("Provider").fill("Dummy Broker");
  await account.getByRole("button", { name: "Add account" }).click();
  await expect(account).toBeHidden();
  await page.getByRole("link", { name: "SHAH-DEMAT" }).click();
  await page.getByRole("button", { name: "Add holding" }).click();
  const holding = page.getByRole("dialog");
  await holding.getByLabel(/^Find instrument/).fill(instrument);
  await holding.getByRole("combobox", { name: "Instrument" }).selectOption({ label: instrument });
  await holding.getByLabel("Quantity").fill("10");
  await holding.getByLabel("Average cost").fill("100");
  await holding.getByLabel("Market value").fill("1200");
  await holding.getByLabel("As-of date").fill("2026-11-30");
  await holding.getByLabel("Reason").fill("Browser test");
  await holding.getByRole("button", { name: "Add holding" }).click();
  await expect(holding).toBeHidden();

  // Generate, follow it, download it.
  await page.goto(clientUrl);
  await page.getByRole("button", { name: "Generate report" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Generate" }).click();
  await expect(dialog.getByText(/^Ready/)).toBeVisible({ timeout: 40_000 });
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: /^Download PDF/ }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^CCL-\d{6}_Portfolio_report_.*2026.*\.pdf$/);
  const saved = testInfo.outputPath(download.suggestedFilename());
  await download.saveAs(saved);
  expect(readFileSync(saved).subarray(0, 5).toString()).toBe("%PDF-");
  await dialog.getByRole("button", { name: "Close" }).first().click();

  // On the client page, and in the archive.
  const section = page.getByRole("region", { name: "Reports" });
  await expect(section.getByText("30-Nov-2026")).toBeVisible();
  await section.getByRole("link", { name: "Open in Reports" }).click();
  await expect(page).toHaveURL(/\/reports\?client=/);
  await expect(page.getByRole("row").filter({ hasText: name }).getByText("Ready")).toBeVisible();
});
