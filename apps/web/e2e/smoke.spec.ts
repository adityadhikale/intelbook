import { expect, test } from "@playwright/test";

test("root redirects to Firm Home", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();
  await expect(page).toHaveTitle("IntelBook");
});
