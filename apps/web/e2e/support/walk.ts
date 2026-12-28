import type { components } from "@packages/acme-api";
import { clerk, setupClerkTestingToken } from "@clerk/testing/playwright";
import { test as base, expect, type Page } from "@playwright/test";
import fs from "fs";
import path from "path";

const ENVIRONMENT = process.env.VITE_FEATURE_ENVIRONMENT ?? "";

const API_BASE =
  process.env.VITE_API_URL || `https://${ENVIRONMENT}api.acme.example.com`;

const NOTES_ROUTE = "/rest/notes/notes";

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

export async function api<T = unknown>(
  page: Page,
  method: "GET" | "POST",
  route: string,
  body?: unknown,
): Promise<T> {
  await page.waitForFunction(() => window.Clerk?.session != null);
  const { status, text } = await page.evaluate(
    async ({ url, method, body }) => {
      const token = await window.Clerk.session!.getToken({ template: "main" });
      const response = await fetch(url, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return { status: response.status, text: await response.text() };
    },
    { url: `${API_BASE}${route}`, method, body },
  );
  if (status >= 400) {
    throw new Error(`${method} ${route} answered ${status}: ${text}`);
  }
  return (text === "" ? null : JSON.parse(text)) as T;
}

export async function confirmed<T = unknown>(
  page: Page,
  route: string,
  body: Record<string, unknown> = {},
): Promise<T> {
  const first = await api<{ confirmation?: string } | null>(
    page,
    "POST",
    route,
    { ...body, confirmation: null },
  );
  if (first === null || typeof first.confirmation !== "string") {
    return first as T;
  }
  return api<T>(page, "POST", route, {
    ...body,
    confirmation: first.confirmation,
  });
}

export async function removeNotes(page: Page, title: string) {
  const listed = await api<components["schemas"]["ListNotesResponse"]>(
    page,
    "GET",
    NOTES_ROUTE,
  );
  for (const note of listed.notes.filter((each) => each.title === title)) {
    await confirmed(page, `${NOTES_ROUTE}/${note.id}/remove`);
  }
}

export { expect };
