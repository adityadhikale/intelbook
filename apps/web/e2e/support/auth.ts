import { expect, type Page } from "@playwright/test";

import type { SeededUser } from "./state";
import { freshCode } from "./totp";

/** Signs in through the sign-in page, answering the MFA step when the user has MFA. */
export async function signIn(page: Page, user: Pick<SeededUser, "email" | "password" | "totpSecret">) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  if (user.totpSecret) {
    await expect(page.getByRole("heading", { name: "Enter your code" })).toBeVisible();
    await page.getByLabel("6-digit code").fill(await freshCode(user.totpSecret));
    await page.getByRole("button", { name: "Continue" }).click();
  }
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();
}

export async function signOut(page: Page, fullName: string) {
  await page.getByRole("button", { name: `Account: ${fullName}` }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
}
