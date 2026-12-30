import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { expectAccessible, tabTo } from "./support/accessibility";
import { signIn } from "./support/auth";
import { downloadAndFill, upload } from "./support/excel";
import { seed } from "./support/state";

// The whole journey of PLAN.md §26.4, from sign-in to the PDF, and what a Viewer sees of it.
// The pages it passes are also checked for accessibility (§19.7). Synthetic data only.

const { run, users } = seed();
const client = `Dummy Journey ${run}`;
const alpha = `Dummy Alpha Motors ${run}`;
const beta = `Dummy Beta Chemicals ${run}`;
const misspelt = beta.replace("Chemicals", "Chemcals");

test.describe.configure({ mode: "serial" });
let clientUrl = "";
let accountUrl = "";
let holderUrl = "";
let uploadUrl = "";
let firstFile = "";

async function addInstrument(page: Page, name: string) {
  await page.goto("/instruments");
  await page.getByRole("button", { name: "Add instrument" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByRole("button", { name: "Add instrument" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
}

/** Ticks every open warning, until the page says the file can be committed. */
async function acknowledgeWarnings(page: Page) {
  const open = page.getByRole("region", { name: "Warnings" }).getByRole("checkbox", { checked: false });
  await expect(async () => {
    if (await open.count()) await open.first().click({ timeout: 2_000 });
    await expect(page.getByText("Everything is in order.")).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 40_000 });
}

async function commit(page: Page) {
  await page.getByRole("button", { name: "Commit", exact: true }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog.getByText(client)).not.toHaveCount(0);
  await expectAccessible(page, "Commit dialog");
  return dialog;
}

const keyFigures = (page: Page) => page.getByRole("region", { name: "Key figures" });

test("an Admin takes a client from the blank template to the PDF", async ({ page }, testInfo) => {
  test.setTimeout(300_000);
  await signIn(page, users.admin);
  await addInstrument(page, alpha);
  await addInstrument(page, beta);

  // A new client.
  await page.goto("/clients");
  await page.getByRole("button", { name: "New client" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Client name").fill(client);
  await dialog.getByRole("checkbox", { name: "Outer PMS", exact: true }).check();
  await expectAccessible(page, "New client dialog");
  await dialog.getByRole("button", { name: "Create client" }).click();
  await expect(page.getByRole("heading", { name: client })).toBeVisible();
  clientUrl = page.url();

  // The blank template, filled in: one line whose value does not add up, one misspelt name.
  const held = { "Account Code": "ACC-1", "As-of Date": "2026-11-30", "Listed (Y/N)": "Y" };
  const first = await downloadAndFill(page, testInfo, "Blank template", {
    Client: [{ set: { "Client Name": client, "Client Type": "family", Status: "active" } }],
    Holders: [{ row: 2, set: { "Holder Code": "H-1", "Holder Name": "Test Holder", "Holder Type": "individual", PAN: "ABCPE1234F" } }],
    Accounts: [
      {
        row: 2,
        set: {
          "Account Code": "ACC-1", "Holder Code": "H-1", "Account Type": "demat", Provider: "Dummy Broker",
          Currency: "INR", "Advised (Y/N)": "Y", Status: "active",
        },
      },
    ],
    "Review Notes": [{ row: 2, set: { Theme: "Dummy theme" } }],
    Equity: [
      { row: 2, set: { ...held, "Instrument Name": alpha, Quantity: 10, "Invested (₹)": 1000, "Current Price (₹)": 100, "Current Value (₹)": 1200 } },
      { row: 3, set: { ...held, "Instrument Name": misspelt, Quantity: 5, "Invested (₹)": 500, "Current Value (₹)": 600 } },
    ],
  });
  firstFile = first;
  await upload(page, first);
  uploadUrl = page.url();

  // Review: the misspelt name is decided, the checks run again, the warnings are accepted.
  await expect(page.getByRole("button", { name: "Commit", exact: true })).toBeDisabled();
  await page.getByRole("tab", { name: /^Equity/ }).click();
  await expect(page.getByText("suggested match").or(page.getByText("not matched yet")).first()).toBeVisible();
  await expectAccessible(page, "Review");
  await page.getByRole("button", { name: new RegExp(`^(Confirm|Use) ${beta}`) }).first().click();
  await expect(page.getByText("Your decisions are saved.")).toBeVisible();
  await page.getByRole("button", { name: "Re-run checks" }).first().click();
  await expect(page.getByText("Your decisions are saved.")).toBeHidden();
  await expect(page.getByText("Ready for review")).toBeVisible({ timeout: 40_000 });
  await expect(page.getByRole("region", { name: "Warnings" }).getByText("W-301")).toBeVisible();
  await acknowledgeWarnings(page);
  let confirm = await commit(page);
  await expect(confirm.getByText("1 account; total value 0 → 1,800.")).toBeVisible();
  await confirm.getByRole("button", { name: "Commit" }).click();
  await expect(page.getByText("This upload was committed")).toBeVisible();
  await expect(page.getByRole("list", { name: "Upload steps" }).locator('[aria-current="step"]')).toContainText("Commit");

  // The overview adds up.
  await page.goto(clientUrl);
  await expect(keyFigures(page)).toContainText("1,800");
  await expect(keyFigures(page)).toContainText("1,500");
  await expectAccessible(page, "Client overview");

  // The next file, with other figures for the same day: the review shows old and new. It keeps
  // the spelling of the first file, which IntelBook knows by now: nothing to decide.
  const second = await downloadAndFill(page, testInfo, "Pre-filled: next update", {
    Equity: [
      { row: { "Instrument Name": alpha }, set: { ...held, Quantity: 10, "Invested (₹)": 1000, "Current Price (₹)": 150, "Current Value (₹)": 1500 } },
      { row: { "Instrument Name": misspelt }, set: { ...held, Quantity: 5, "Invested (₹)": 500, "Current Value (₹)": 600 } },
    ],
  });
  await upload(page, second);
  await page.getByRole("tab", { name: /^Equity/ }).click();
  const changed = page.getByRole("tabpanel").getByRole("row").filter({ hasText: alpha });
  await expect(changed.locator("del").filter({ hasText: "1,200" })).toBeVisible();
  await expect(changed.locator("ins").filter({ hasText: "1,500" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Decisions needed" })).toHaveCount(0);
  await acknowledgeWarnings(page);
  confirm = await commit(page);
  await expect(confirm.getByText("1 account; total value 1,800 → 2,100.")).toBeVisible();
  await confirm.getByRole("button", { name: "Commit" }).click();
  await expect(page.getByText("This upload was committed")).toBeVisible();
  await page.goto(clientUrl);
  await expect(keyFigures(page)).toContainText("2,100");

  // The first version comes back as a third one.
  await page.getByRole("link", { name: "ACC-1" }).first().click();
  await expect(page.getByRole("heading", { name: "ACC-1" })).toBeVisible();
  accountUrl = page.url();
  await page.getByRole("button", { name: "Restore 30-Nov-2026 v1" }).click();
  const restore = page.getByRole("alertdialog");
  await restore.getByLabel("Reason").fill("Browser test");
  await expectAccessible(page, "Restore dialog");
  await restore.getByRole("button", { name: "Restore version" }).click();
  await expect(restore).toBeHidden();
  await expect(page.getByRole("button", { name: "View 30-Nov-2026 v3" })).toBeVisible();
  await expectAccessible(page, "Account");
  await page.goto(clientUrl);
  await expect(keyFigures(page)).toContainText("1,800");

  // The PDF.
  await page.getByRole("button", { name: "Generate report" }).click();
  const report = page.getByRole("dialog");
  await expectAccessible(page, "Report dialog");
  await report.getByRole("button", { name: "Generate" }).click();
  await expect(report.getByText(/^Ready/)).toBeVisible({ timeout: 40_000 });
  const [pdf] = await Promise.all([
    page.waitForEvent("download"),
    report.getByRole("button", { name: /^Download PDF/ }).click(),
  ]);
  const saved = testInfo.outputPath("report.pdf");
  await pdf.saveAs(saved);
  expect(readFileSync(saved).subarray(0, 5).toString()).toBe("%PDF-");
});

test("a file can be uploaded, reviewed and discarded with the keyboard alone", async ({ page }) => {
  await signIn(page, users.admin);
  await page.goto("/uploads");
  const focused = page.locator(":focus");
  const chooser = page.waitForEvent("filechooser");
  await tabTo(page, "Choose a file");
  await page.keyboard.press("Enter");
  await (await chooser).setFiles(firstFile);
  await tabTo(page, "Upload file");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Ready for review")).toBeVisible({ timeout: 40_000 });
  await expect(page.getByRole("tab").first()).toBeVisible();

  // The sheets: one stop, then the arrow keys.
  await tabTo(page, /^Accounts/);
  await page.keyboard.press("ArrowRight");
  await expect(focused).toHaveAccessibleName(/^Client/);
  await expect(focused).toHaveAttribute("aria-selected", "true");

  // Escape closes the dialog and goes back to where you were.
  await tabTo(page, "Discard");
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("alertdialog");
  await expect(dialog.locator(":focus")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(focused).toHaveAccessibleName("Discard");
  await page.keyboard.press("Enter");
  await expect(dialog.locator(":focus")).toHaveCount(1);
  await tabTo(page, "Discard");
  await page.keyboard.press("Enter");
  await expect(page.getByText("This upload was discarded.")).toBeVisible();
});

test("the other pages are accessible to an Admin", async ({ page }) => {
  test.setTimeout(300_000);
  await page.goto("/login");
  await expectAccessible(page, "Sign in");
  await signIn(page, users.admin);
  // A firm view, so that the board has a row for this check and for the Viewer's.
  await page.goto("/advisory");
  await page.getByRole("button", { name: "Add view" }).click();
  const adding = page.getByRole("dialog");
  await adding.getByLabel(/^Find instrument/).fill(alpha);
  await expect(adding.getByRole("option", { name: alpha })).toBeAttached();
  await adding.getByLabel(/^Instrument/).selectOption({ label: alpha });
  await expectAccessible(page, "Add firm view dialog");
  await adding.getByRole("button", { name: "Add view" }).click();
  await expect(page.getByRole("button", { name: `Change view on ${alpha}` })).toBeVisible();
  const pages = [
    "/dashboard", "/clients", `${clientUrl}/consolidated`, `${clientUrl}/advisory`, "/instruments", "/products",
    "/advisory", "/advisory?tab=actions", "/advisory?tab=requests", "/advisory?tab=concentration",
    "/uploads", uploadUrl, "/reports", accountUrl, "/profile", "/admin/users", "/admin/templates", "/admin/settings",
    "/admin/audit-log", "/admin/restore",
  ];
  for (const url of pages) {
    await page.goto(url);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expectAccessible(page, url);
  }
});

// Buttons, links and boxes that change something. Reports are for every role (PLAN.md §16).
const CHANGES =
  /^(new|add|edit|change|delete|remove|restore|upload|download (blank )?template|merge|verify|mark|commit|discard|invite|archive|reveal|save|close account|end|unverify|override)\b/i;

async function controls(page: Page): Promise<string[]> {
  // The advisory records arrive after the page itself.
  if (/clients\/.+\/advisory$/.test(page.url())) await expect(page.getByText("Dummy theme").first()).toBeVisible();
  const found: string[] = [];
  for (const role of ["button", "link", "menuitem"] as const) {
    for (const item of await page.getByRole(role).all()) {
      const name = ((await item.getAttribute("aria-label")) ?? (await item.innerText())).trim();
      if (CHANGES.test(name)) found.push(name);
    }
  }
  return found;
}

test("a Viewer sees the client but nothing that changes it", async ({ page }) => {
  test.setTimeout(300_000);
  await signIn(page, users.viewer);
  await page.goto(clientUrl);
  await expect(keyFigures(page)).toContainText("1,800");
  holderUrl = (await page.getByRole("link", { name: "Test Holder", exact: true }).first().getAttribute("href"))!;
  await page.goto("/instruments");
  const instrument = await page.getByRole("link", { name: alpha }).first().getAttribute("href");
  for (const url of [
    "/dashboard", "/clients", clientUrl, accountUrl, holderUrl, `${clientUrl}/consolidated`, `${clientUrl}/advisory`,
    "/instruments", instrument!, "/products", "/reports", "/advisory", "/advisory?tab=actions", "/advisory?tab=concentration",
  ]) {
    await page.goto(url);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect.soft(await controls(page), url).toEqual([]);
    await expectAccessible(page, `${url} as a Viewer`);
  }
  for (const url of ["/uploads", uploadUrl, "/admin/users", "/admin/templates", "/admin/settings", "/admin/audit-log", "/admin/restore"]) {
    await page.goto(url);
    await expect.soft(page.getByText("You do not have access to this page."), url).toBeVisible();
  }
});

test("the check for a Viewer would notice the controls of an Analyst", async ({ page }) => {
  await signIn(page, users.admin);
  for (const [url, control] of [
    [clientUrl, "Download template"], [accountUrl, "Restore 30-Nov-2026 v1"], [holderUrl, "Reveal"],
    [`${clientUrl}/advisory`, "Archive Dummy theme"], ["/instruments", "Add instrument"], ["/advisory", `Change view on ${alpha}`], ["/uploads", "Upload file"],
  ]) {
    await page.goto(url);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect.soft(await controls(page), url).toContain(control);
  }
});
