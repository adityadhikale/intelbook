import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { signIn } from "./support/auth";
import { seed } from "./support/state";

// Admin → Templates against the real API (PLAN.md M11, §9.7). The new version is never made
// current here: the other specs download and upload the one from the release.

const { admin } = seed().users;

test("an Admin adds a template version and stops accepting it", async ({ page }) => {
  await signIn(page, admin);
  await page.getByRole("link", { name: "Templates" }).click();
  await expect(page.getByRole("heading", { name: "Templates" })).toBeVisible();
  const versions = page.getByRole("row").filter({ hasText: /IB-T1\.\d+/ });
  await expect(versions.filter({ hasText: "Current" })).toContainText("IB-T1.0");

  const newest = Number(/IB-T1\.(\d+)/.exec(await versions.first().innerText())![1]);
  const version = `IB-T1.${newest + 1}`;
  const file = path.resolve(__dirname, "../../../packages/template-spec/spec/IB-T1.0.json");
  const spec = { ...(JSON.parse(readFileSync(file, "utf-8")) as Record<string, unknown>), version };
  await page.getByLabel("Choose the template spec file").setInputFiles({
    name: `${version}.json`, mimeType: "application/json", buffer: Buffer.from(JSON.stringify(spec)),
  });
  const row = page.getByRole("row").filter({ hasText: version });
  await expect(row).toContainText("Accepted");

  await row.getByRole("button", { name: `Stop accepting ${version}` }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Stop accepting" }).click();
  await expect(row).toContainText("Not accepted");
});
