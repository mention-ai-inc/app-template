import { createServer } from "@/server.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { tools } from "@packages/acme-tools";
import { afterEach, describe, expect, it, vi } from "vitest";

async function connect(): Promise<Client> {
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  await createServer("token", "https://api.example.com").connect(serverSide);
  const client = new Client({ name: "test", version: "0" });
  await client.connect(clientSide);
  return client;
}

function textOf(result: Awaited<ReturnType<Client["callTool"]>>): string {
  const [content] = result.content as { type: string; text?: string }[];
  return content?.type === "text" ? (content.text ?? "") : "";
}

describe("the committed manifest", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("is exactly what the server lists to a member", async () => {
    const client = await connect();
    const listed = (await client.listTools()).tools.map((tool) => tool.name);
    const declared = tools()
      .filter((tool) => tool.who_may_call.includes("member"))
      .map((tool) => tool.name);
    expect(listed).toEqual(declared);
  });

  it("lists the notes tools with hints from their method and whether they ask first", async () => {
    const client = await connect();
    const hints = Object.fromEntries(
      (await client.listTools()).tools.map((tool) => [
        tool.name,
        tool.annotations,
      ]),
    );
    expect(hints).toEqual({
      create_note: { readOnlyHint: false, destructiveHint: false },
      list_notes: { readOnlyHint: true, destructiveHint: false },
      remove_note: { readOnlyHint: false, destructiveHint: true },
    });
  });

  it("removes a note only once the preview it showed is confirmed", async () => {
    const preview = {
      id: "n1",
      title: "Standup",
      is_summarizing: false,
      summary: "Shipped.",
      created_at: "2026-12-09T10:00:00Z",
    };
    const fetched = vi.fn(async (_url: URL, _init: RequestInit) =>
      fetched.mock.calls.length === 1
        ? Response.json({ preview, confirmation: "c-1" })
        : Response.json({ note_id: "n1" }),
    );
    vi.stubGlobal("fetch", fetched);
    const client = await connect();

    const asked = await client.callTool({
      name: "remove_note",
      arguments: { note_id: "n1", confirmation: null },
    });
    const done = await client.callTool({
      name: "remove_note",
      arguments: { note_id: "n1", confirmation: "c-1" },
    });

    expect(textOf(asked)).toBe(
      `${JSON.stringify(preview)}\n\nNothing has changed yet. To go ahead, call remove_note again with the same input and confirmation set to "c-1".`,
    );
    expect(textOf(done)).toBe('{"note_id":"n1"}');
    expect(
      fetched.mock.calls.map(([url, init]) => [
        init.method,
        url.toString(),
        JSON.parse(String(init.body)),
      ]),
    ).toEqual([
      [
        "POST",
        "https://api.example.com/rest/notes/notes/n1/remove",
        { confirmation: null },
      ],
      [
        "POST",
        "https://api.example.com/rest/notes/notes/n1/remove",
        { confirmation: "c-1" },
      ],
    ]);
  });
});
