import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, type Page, type TestInfo } from "@playwright/test";

type Cell = string | number;
export type Cells = Record<string, { row?: number | Record<string, Cell>; set: Record<string, Cell> }[]>;

/** Downloads a template from the client page's menu and fills it in. Returns the file's path. */
export async function downloadAndFill(page: Page, testInfo: TestInfo, mode: string, cells: Cells): Promise<string> {
  await page.getByRole("button", { name: "Download template" }).click();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: mode }).click(),
  ]);
  const blank = testInfo.outputPath(download.suggestedFilename());
  await download.saveAs(blank);
  const filled = blank.replace(/\.xlsx$/, "_filled.xlsx");
  execFileSync("uv", ["run", "python", "-m", "tests.fill_template", blank, filled], {
    cwd: path.join(__dirname, "..", "..", "..", "api"),
    input: JSON.stringify(cells),
  });
  return filled;
}

/** Sends a file through the upload page and waits until it is ready for review. */
export async function upload(page: Page, file: string) {
  await page.goto("/uploads");
  await page.getByLabel("Choose the .xlsx file").setInputFiles(file);
  await page.getByRole("button", { name: "Upload file" }).click();
  await expect(page.getByText("Ready for review")).toBeVisible({ timeout: 40_000 });
}
