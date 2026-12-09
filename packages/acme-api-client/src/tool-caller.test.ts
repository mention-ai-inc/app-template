import { describe, expect, it, vi } from "vitest";
import { createToolCaller } from "./tool-caller";

const manifest = vi.hoisted(() => ({
  tools: [
    {
      name: "view_note",
      description: "View a note.",
      input_schema: {
        type: "object",
        properties: { note_id: { type: "string" } },
        required: ["note_id"],
      },
      who_may_call: ["admin", "member"],
      asks_first: false,
      withheld_words: false,
      service: "notes",
      method: "GET",
      path: "/rest/notes/notes/{note_id}",
      path_params: ["note_id"],
      query_params: [],
      body_fields: [],
    },
    {
      name: "archive_note",
      description: "Archive a note.",
      input_schema: {
        type: "object",
        properties: {
          note_id: { type: "string" },
          confirmation: { type: "string" },
        },
        required: ["note_id"],
      },
      who_may_call: ["admin"],
      asks_first: true,
      withheld_words: false,
      service: "notes",
      method: "POST",
      path: "/rest/notes/notes/{note_id}/archive",
      path_params: ["note_id"],
      query_params: [],
      body_fields: ["confirmation"],
    },
  ],
}));

vi.mock("../../acme-tools/manifest.json", () => ({ default: manifest }));

function callerAnswering(response: () => Response) {
  const fetched = vi.fn(async (_url: string, _init: RequestInit) => response());
  const caller = createToolCaller({
    baseUrl: "https://api.example.com",
    getToken: async () => "token",
    fetch: fetched as unknown as typeof fetch,
  });
  return { caller, fetched };
}

describe("createToolCaller", () => {
  it("sends a read without an idempotency key", async () => {
    const { caller, fetched } = callerAnswering(() =>
      Response.json({ id: "n1" }),
    );
    const outcome = await caller.call(
      "view_note",
      { note_id: "n1" },
      { idempotencyKey: "key" },
    );
    expect(outcome).toEqual({
      kind: "done",
      data: { id: "n1" },
      text: '{"id":"n1"}',
    });
    const [url, init] = fetched.mock.calls[0]!;
    expect(url).toBe("https://api.example.com/rest/notes/notes/n1");
    expect(new Headers(init.headers).get("Idempotency-Key")).toBeNull();
  });

  it("returns the preview an asks-first tool answers with", async () => {
    const { caller, fetched } = callerAnswering(() =>
      Response.json({ preview: { title: "Standup" }, confirmation: "c1" }),
    );
    const outcome = await caller.call(
      "archive_note",
      { note_id: "n1" },
      { idempotencyKey: "key" },
    );
    expect(outcome).toMatchObject({
      kind: "asks_first",
      preview: { title: "Standup" },
      confirmation: "c1",
    });
    const [, init] = fetched.mock.calls[0]!;
    expect(new Headers(init.headers).get("Idempotency-Key")).toBe("key");
  });

  it("returns the route's refusal", async () => {
    const { caller } = callerAnswering(() =>
      Response.json({ detail: "Only an admin may." }, { status: 403 }),
    );
    expect(await caller.call("archive_note", { note_id: "n1" })).toEqual({
      kind: "refused",
      status: 403,
      detail: "Only an admin may.",
    });
  });

  it("refuses a tool the manifest does not have without calling the API", async () => {
    const { caller, fetched } = callerAnswering(() => Response.json({}));
    expect(await caller.call("no_such_tool", {})).toMatchObject({
      kind: "refused",
      status: 404,
    });
    expect(fetched).not.toHaveBeenCalled();
  });
});
