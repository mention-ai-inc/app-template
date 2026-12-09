import {
  callTool,
  offered,
  type Caller,
  type ToolCallRecord,
} from "@/tools.js";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../packages/acme-tools/manifest.json", async () => ({
  default: (await import("@/manifest.fixture.js")).FIXTURE_MANIFEST,
}));

const ADMIN: Caller = {
  apiUrl: "https://api.example.com",
  token: "token",
  role: "admin",
};

const MEMBER: Caller = { ...ADMIN, role: "member" };

function answering(...responses: Response[]) {
  const fetched = vi.fn(async (_url: URL, _init: RequestInit) =>
    responses.shift()!,
  );
  vi.stubGlobal("fetch", fetched);
  const sent = () =>
    fetched.mock.calls.map(([url, init]) => ({
      method: init.method,
      url: url.toString(),
      idempotencyKey: new Headers(init.headers).get("Idempotency-Key"),
      authorization: new Headers(init.headers).get("Authorization"),
      body: init.body === undefined ? undefined : JSON.parse(String(init.body)),
    }));
  return { fetched, sent };
}

function text(result: Awaited<ReturnType<typeof callTool>>): string {
  const [content] = result.content;
  return content?.type === "text" ? content.text : "";
}

describe("offered", () => {
  it("declares each tool the role may call with its manifest input schema", () => {
    const admin = offered("admin");
    expect(admin.map((tool) => tool.name)).toEqual([
      "view_note",
      "create_note",
      "archive_note",
    ]);
    expect(admin[0]).toEqual({
      name: "view_note",
      description: "View a note.",
      inputSchema: {
        type: "object",
        properties: { note_id: { type: "string" } },
        required: ["note_id"],
      },
      annotations: { readOnlyHint: true, destructiveHint: false },
    });
    expect(admin[2]?.annotations).toEqual({
      readOnlyHint: false,
      destructiveHint: true,
    });
  });

  it("gives a member no admin tools", () => {
    expect(offered("member").map((tool) => tool.name)).toEqual([
      "view_note",
      "create_note",
      "write_diary",
    ]);
  });
});

describe("callTool", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads with the path parameter filled and no idempotency key", async () => {
    const { sent } = answering(Response.json({ id: "n 1" }));
    const result = await callTool("view_note", { note_id: "n 1" }, MEMBER);
    expect(result).toEqual({
      content: [{ type: "text", text: '{"id":"n 1"}' }],
      isError: false,
    });
    expect(sent()).toEqual([
      {
        method: "GET",
        url: "https://api.example.com/rest/notes/notes/n%201",
        idempotencyKey: null,
        authorization: "Bearer token",
        body: undefined,
      },
    ]);
  });

  it("posts the body fields with a fresh idempotency key on every call", async () => {
    const { sent } = answering(
      Response.json({ id: "n1" }),
      Response.json({ id: "n2" }),
    );
    const args = { title: "Standup", body: "Shipped.", extra: "dropped" };
    await callTool("create_note", args, MEMBER);
    await callTool("create_note", args, MEMBER);
    const [first, second] = sent();
    expect(first).toMatchObject({
      method: "POST",
      url: "https://api.example.com/rest/notes/notes",
      body: { title: "Standup", body: "Shipped." },
    });
    expect(first?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
    expect(second?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
    expect(second?.idempotencyKey).not.toBe(first?.idempotencyKey);
  });

  it("answers an asks-first tool's preview, then acts when called again with the confirmation", async () => {
    const { sent } = answering(
      Response.json({ preview: { title: "Standup" }, confirmation: "c-1" }),
      Response.json({ id: "n1", archived: true }),
    );
    const asked = await callTool("archive_note", { note_id: "n1" }, ADMIN);
    expect(asked.isError).toBe(false);
    expect(text(asked)).toBe(
      '{"title":"Standup"}\n\nNothing has changed yet. To go ahead, call archive_note again with the same input and confirmation set to "c-1".',
    );
    const done = await callTool(
      "archive_note",
      { note_id: "n1", confirmation: "c-1" },
      ADMIN,
    );
    expect(text(done)).toBe('{"id":"n1","archived":true}');
    expect(sent().map((request) => request.body)).toEqual([
      {},
      { confirmation: "c-1" },
    ]);
  });

  it("refuses a tool the caller's role may not call without calling the API", async () => {
    const { fetched } = answering();
    const result = await callTool("archive_note", { note_id: "n1" }, MEMBER);
    expect(result).toEqual({
      content: [
        {
          type: "text",
          text: "There is no tool named archive_note for this member.",
        },
      ],
      isError: true,
    });
    expect(fetched).not.toHaveBeenCalled();
  });

  it("refuses a tool the manifest does not have", async () => {
    const { fetched } = answering();
    const result = await callTool("no_such_tool", {}, ADMIN);
    expect(result.isError).toBe(true);
    expect(fetched).not.toHaveBeenCalled();
  });

  it("names a missing path parameter without calling the API", async () => {
    const { fetched } = answering();
    const result = await callTool("view_note", {}, MEMBER);
    expect(text(result)).toBe("The tool input is missing note_id.");
    expect(result.isError).toBe(true);
    expect(fetched).not.toHaveBeenCalled();
  });

  it("returns the route's refusal as it worded it", async () => {
    answering(Response.json({ detail: "Note not found." }, { status: 404 }));
    const result = await callTool("view_note", { note_id: "n1" }, MEMBER);
    expect(result).toEqual({
      content: [{ type: "text", text: "Note not found." }],
      isError: true,
    });
  });

  it("says Done when the route answers nothing", async () => {
    answering(new Response(null, { status: 204 }));
    const result = await callTool("view_note", { note_id: "n1" }, MEMBER);
    expect(text(result)).toBe("Done.");
  });

  it("returns an unreachable API as an error", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("fetch failed");
      }),
    );
    const result = await callTool("view_note", { note_id: "n1" }, MEMBER);
    expect(result).toEqual({
      content: [{ type: "text", text: "fetch failed" }],
      isError: true,
    });
  });

  it("logs a call's arguments, and withholds a withheld-words tool's", async () => {
    answering(Response.json({ id: "n1" }), Response.json({ id: "d1" }));
    const records: ToolCallRecord[] = [];
    const log = (record: ToolCallRecord) => records.push(record);
    await callTool("create_note", { title: "T", body: "B" }, MEMBER, log);
    const diary = await callTool(
      "write_diary",
      { words: "Dear diary" },
      MEMBER,
      log,
    );
    expect(text(diary)).toBe('{"id":"d1"}');
    expect(records).toEqual([
      {
        tool: "create_note",
        status: 200,
        arguments: { title: "T", body: "B" },
      },
      { tool: "write_diary", status: 200, arguments: "[withheld]" },
    ]);
    expect(JSON.stringify(records)).not.toContain("Dear diary");
  });
});
