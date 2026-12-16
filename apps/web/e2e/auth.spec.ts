import { expect, type Page, test } from "@playwright/test";

import { signIn, signOut } from "./support/auth";
import { emailedLink, seed } from "./support/state";
import { freshCode } from "./support/totp";

// Against the real API and test database (PLAN.md §26.4, Phase 0 acceptance in §26.7): an
// Admin invites a user, the user sets a password (and, as an Admin, MFA) and signs in.

const { run, users } = seed();
const { admin, viewer, analyst } = users;

const mainNav = (page: Page) => page.getByRole("navigation", { name: "Main" });
// Next.js keeps an empty role="alert" route announcer on every page.
const formError = (page: Page) => page.getByRole("alert").filter({ hasText: /\S/ });

async function invite(page: Page, fullName: string, email: string, role: "Analyst" | "Admin") {
  await mainNav(page).getByRole("link", { name: "Users" }).click();
  await expect(page.getByRole("heading", { name: "Users" })).toBeVisible();
  await page.getByRole("button", { name: "Invite user" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Full name").fill(fullName);
  await dialog.getByLabel("Email").fill(email);
  await dialog.getByLabel("Role").click();
  await page.getByRole("option", { name: role }).click();
  await dialog.getByRole("button", { name: "Send invitation" }).click();
  await expect(page.getByText(`Invitation sent to ${email}.`)).toBeVisible();
  await expect(page.getByRole("cell", { name: email })).toBeVisible();
}

async function setPassword(page: Page, link: string, password: string) {
  await page.goto(link);
  await expect(page.getByRole("heading", { name: "Welcome to IntelBook" })).toBeVisible();
  await page.getByLabel("New password", { exact: true }).fill(password);
  await page.getByLabel("Repeat new password").fill(password);
  await page.getByRole("button", { name: "Set password" }).click();
}

test("an Admin signs in with a password and an MFA code", async ({ page }) => {
  await signIn(page, admin);
  await expect(mainNav(page).getByRole("link", { name: "Users" })).toBeVisible();
  await expect(page.getByRole("button", { name: `Account: ${admin.fullName}` })).toBeVisible();
});

test("a wrong password is refused without saying which part was wrong", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(admin.email);
  await page.getByLabel("Password", { exact: true }).fill("not-the-password-at-all");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(formError(page)).toHaveText("Email or password is incorrect.");
  await expect(page).toHaveURL(/\/login$/);
});

test("an invited Analyst sets a password and signs in", async ({ page }) => {
  const email = `new-analyst-${run}@crest.test`;
  const name = "Neha Newanalyst";
  const password = "copper-lantern-meadow-58";
  await signIn(page, admin);
  await invite(page, name, email, "Analyst");
  await signOut(page, admin.fullName);

  await setPassword(page, await emailedLink(email, "invite"), password);
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();
  await expect(mainNav(page).getByRole("link", { name: "Users" })).toHaveCount(0);

  await signOut(page, name);
  await signIn(page, { email, password, totpSecret: null });
});

test("an invited Admin must set up MFA before using IntelBook", async ({ page }) => {
  const email = `new-admin-${run}@crest.test`;
  const name = "Arjun Newadmin";
  const password = "harbour-thistle-granite-63";
  await signIn(page, admin);
  await invite(page, name, email, "Admin");
  await signOut(page, admin.fullName);

  await setPassword(page, await emailedLink(email, "invite"), password);
  await expect(page.getByRole("heading", { name: "Set up MFA" })).toBeVisible();
  const key = (await page.getByLabel("Set-up key").textContent())?.replace(/\s/g, "") ?? "";
  expect(key).toMatch(/^[A-Z2-7]{16,}$/);
  await page.getByLabel("6-digit code").fill(await freshCode(key));
  await page.getByRole("button", { name: "Confirm" }).click();

  await expect(page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem")).not.toHaveCount(0);
  await page.getByLabel("I have saved my recovery codes").check();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(mainNav(page).getByRole("link", { name: "Users" })).toBeVisible();

  await signOut(page, name);
  await signIn(page, { email, password, totpSecret: key });
});

test("a Viewer cannot reach the Admin pages", async ({ page }) => {
  await signIn(page, viewer);
  await expect(mainNav(page).getByRole("link", { name: "Users" })).toHaveCount(0);
  await page.goto("/admin/users");
  await expect(page.getByText("You do not have access to this page.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Invite user" })).toHaveCount(0);
});

test("the session survives a reload and ends on sign-out", async ({ page }) => {
  await signIn(page, viewer);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Firm Home" })).toBeVisible();
  await signOut(page, viewer.fullName);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
});

test("a deactivated user can no longer sign in", async ({ page }) => {
  await signIn(page, admin);
  await mainNav(page).getByRole("link", { name: "Users" }).click();
  await page.getByRole("button", { name: `Actions for ${analyst.fullName}` }).click();
  await page.getByRole("menuitem", { name: "Deactivate" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Deactivate" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await signOut(page, admin.fullName);

  await page.goto("/login");
  await page.getByLabel("Email").fill(analyst.email);
  await page.getByLabel("Password", { exact: true }).fill(analyst.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(formError(page)).toHaveText("Email or password is incorrect.");
});

test("an Admin deletes a pending invitation after typing the email", async ({ page }) => {
  const email = `withdrawn-${run}@crest.test`;
  const name = "Wendy Withdrawn";
  await signIn(page, admin);
  await invite(page, name, email, "Analyst");
  await page.getByRole("button", { name: `Actions for ${name}` }).click();
  await page.getByRole("menuitem", { name: "Delete permanently" }).click();
  const dialog = page.getByRole("alertdialog");
  const confirm = dialog.getByRole("button", { name: "Delete permanently" });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(`Type ${email} to confirm`).fill(email);
  await confirm.click();
  await expect(page.getByText("User deleted.")).toBeVisible();
  await expect(page.getByRole("cell", { name: email })).toHaveCount(0);
});

test("the API refuses calls that skip the web server", async ({ page }) => {
  const apiPort = process.env.IB_E2E_API_PORT ?? "8100";
  const direct = await page.request.get(`http://127.0.0.1:${apiPort}/api/v1/intelbook/auth/me`);
  expect(direct.status()).toBe(403);
  const forged = await page.request.get(`http://127.0.0.1:${apiPort}/api/v1/intelbook/auth/me`, {
    headers: { "X-IB-Proxy-Secret": "guessed-".repeat(8) },
  });
  expect(forged.status()).toBe(403);
  const health = await page.request.get(`http://127.0.0.1:${apiPort}/api/v1/intelbook/health`);
  expect(health.status()).toBe(200);
});

test("there is no sign-up route in the API", async ({ page }) => {
  for (const route of ["/auth/signup", "/auth/register", "/users"]) {
    const response = await page.request.post(`/api/v1/intelbook${route}`, { data: {} });
    expect([404, 405]).toContain(response.status());
  }
});
