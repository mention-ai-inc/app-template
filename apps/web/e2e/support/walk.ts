import { clerk, setupClerkTestingToken } from "@clerk/testing/playwright";
import { test as base, expect, type Page } from "@playwright/test";
import fs from "fs";
import path from "path";

export const ORGANIZATION = process.env.WALK_ORGANIZATION ?? "";

export const USERS = {
  admin: process.env.WALK_ADMIN_EMAIL ?? "",
  member: process.env.WALK_MEMBER_EMAIL ?? "",
};

export type Role = keyof typeof USERS;

export const ROLES = Object.keys(USERS) as Role[];

export const NONCE = Date.now().toString(36);

export function stateOf(role: Role): string {
  return path.join(import.meta.dirname, "..", ".auth", `${role}.json`);
}

export function unique(name: string): string {
  return `walk-${NONCE}-${name}`;
}

export const test = base.extend({
  page: async ({ page }, use) => {
    await setupClerkTestingToken({ page });
    await use(page);
  },
});

export function as(role: Role) {
  test.use({ storageState: stateOf(role) });
  test.beforeEach(() => {
    test.skip(!fs.existsSync(stateOf(role)), `No ${role} test user`);
  });
}

export async function signIn(page: Page, email: string): Promise<boolean> {
  const origin = new URL(base.info().project.use.baseURL!).origin;
  const elsewhere = (url: URL) => url.origin !== origin;
  await page.route(elsewhere, (route) =>
    route.request().isNavigationRequest() &&
    route.request().frame() === page.mainFrame()
      ? route.abort()
      : route.fallback(),
  );
  try {
    await page.goto("/");
    await clerk.signIn({ page, emailAddress: email });
    return true;
  } catch {
    return false;
  } finally {
    await page.unroute(elsewhere);
  }
}

export async function chooseOrganization(page: Page, name: string) {
  await page.waitForFunction(() => window.Clerk?.user != null);
  await page.evaluate(async (name) => {
    const membership = window.Clerk.user?.organizationMemberships.find(
      (each) => each.organization.name === name,
    );
    if (membership === undefined) {
      throw new Error(`Not a member of ${name}`);
    }
    await window.Clerk.setActive({ organization: membership.organization.id });
  }, name);
}

export async function notes(page: Page) {
  await page.goto("/notes");
  await expect(
    page.getByRole("heading", { level: 1, name: "Notes" }),
  ).toBeVisible({ timeout: 30_000 });
}

export { expect };
