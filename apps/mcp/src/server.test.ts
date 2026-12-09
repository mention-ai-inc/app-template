import { createServer } from "@/server.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { describe, expect, it, vi } from "vitest";

vi.mock("../../../packages/acme-tools/manifest.json", async () => ({
  default: (await import("@/manifest.fixture.js")).FIXTURE_MANIFEST,
}));

function tokenFor(orgRole: string): string {
  const payload = Buffer.from(JSON.stringify({ org_role: orgRole })).toString(
    "base64url",
  );
  return `header.${payload}.signature`;
}

async function connect(token: string): Promise<Client> {
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  await createServer(token, "https://api.example.com", () => {}).connect(
    serverSide,
  );
  const client = new Client({ name: "test", version: "0" });
  await client.connect(clientSide);
  return client;
}

describe("createServer", () => {
  it("lists admin tools only to admins", async () => {
    const admin = await connect(tokenFor("org:admin"));
    const member = await connect(tokenFor("org:member"));
    const adminTools = (await admin.listTools()).tools.map((tool) => tool.name);
    const memberTools = (await member.listTools()).tools.map(
      (tool) => tool.name,
    );
    expect(adminTools).toContain("archive_note");
    expect(memberTools).not.toContain("archive_note");
    expect(memberTools).toContain("view_note");
  });

  it("refuses a tool the member may not call", async () => {
    const member = await connect(tokenFor("org:member"));
    const result = await member.callTool({
      name: "archive_note",
      arguments: { note_id: "n1" },
    });
    expect(result.isError).toBe(true);
  });
});
