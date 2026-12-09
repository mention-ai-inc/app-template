import { expect, test as setup } from "@playwright/test";
import fs from "fs";
import path from "path";

import {
  chooseOrganization,
  notes,
  ORGANIZATION,
  ROLES,
  signIn,
  stateOf,
  USERS,
} from "./support/walk";

setup.describe.configure({ mode: "serial" });

setup("each run signs in afresh", async () => {
  fs.rmSync(path.dirname(stateOf("admin")), { recursive: true, force: true });
});

for (const role of ROLES) {
  setup(`sign in as ${role}`, async ({ page }) => {
    const email = USERS[role];
    setup.skip(email === "", `No ${role} test user`);
    const signedIn = await signIn(page, email);
    setup.skip(!signedIn, `No ${role} test user`);
    expect(
      ORGANIZATION,
      "WALK_ORGANIZATION names the walk's organization",
    ).not.toBe("");
    await chooseOrganization(page, ORGANIZATION);
    await notes(page);
    await page.context().storageState({ path: stateOf(role) });
  });
}
