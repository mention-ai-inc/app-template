import { as, expect, notes, test, unique } from "./support/walk";

test.describe("notes, as a member", () => {
  as("member");

  test("W-001 A member creates a note and sees it in the list", async ({
    page,
  }) => {
    const title = unique("note");
    await notes(page);
    await page.getByLabel("Title").fill(title);
    await page.getByLabel("Body").fill("Written by the walk.");
    await page.getByRole("button", { name: "Save note" }).click();
    await expect(
      page.getByRole("listitem").filter({
        has: page.getByRole("heading", { name: title, exact: true }),
      }),
    ).toBeVisible();
    await expect(page.getByLabel("Title")).toHaveValue("");
  });
});
