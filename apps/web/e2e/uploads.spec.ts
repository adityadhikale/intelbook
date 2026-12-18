import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Download a template for a client, upload it again, and see it read (PLAN.md M3, M4, §19.6).
// Synthetic data only.

const { run, users } = seed();
const { admin } = users;

test("an Admin downloads a client's template, uploads it and sees it read", async ({ page }, testInfo) => {
  const name = `Dummy Uploads ${run}`;
  await signIn(page, admin);

  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Client name").fill(name);
  await dialog.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await dialog.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  // Step 1: the pre-filled file for this client.
  await page.getByRole("button", { name: /Download template/ }).click();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "Pre-filled: current data" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^IntelBook_CCL-\d{6}_\d{4}-\d{2}-\d{2}_current\.xlsx$/);
  const saved = testInfo.outputPath(download.suggestedFilename());
  await download.saveAs(saved);

  // Step 2: send it.
  await page.getByRole("link", { name: "Upload" }).first().click();
  await expect(page.getByRole("heading", { name: "Upload", exact: true })).toBeVisible();
  await page.getByLabel("Choose the .xlsx file").setInputFiles(saved);
  await page.getByRole("button", { name: "Upload file" }).click();

  // Step 3: the worker reads it and the page shows who it is for.
  await expect(page).toHaveURL(/\/uploads\/[0-9a-f-]{36}$/);
  await expect(page.getByText(name)).toBeVisible();
  await expect(page.getByText(/rows read · \d+ added · \d+ updated · \d+ removed · \d+ warnings · 0 errors/)).toBeVisible();
  await expect(page.getByText("Ready for review")).toBeVisible();
  await page.getByRole("link", { name: "Go to the client" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  // The same file again is flagged as a duplicate.
  await page.goto("/uploads");
  await page.getByLabel("Choose the .xlsx file").setInputFiles(saved);
  await page.getByRole("button", { name: "Upload file" }).click();
  await expect(page.getByText(/This exact file was uploaded on/)).toBeVisible();
});

test("a file that is not .xlsx is stopped before it is sent", async ({ page }, testInfo) => {
  await signIn(page, admin);
  await page.goto("/uploads");
  const notes = testInfo.outputPath("notes.xls");
  await import("node:fs").then((fs) => fs.writeFileSync(notes, "not a workbook"));
  await page.getByLabel("Choose the .xlsx file").setInputFiles(notes);
  await expect(page.getByText("Only .xlsx files")).toBeVisible();
  await expect(page.getByRole("button", { name: "Upload file" })).toBeDisabled();
});
