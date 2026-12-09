import { createServer } from "@/server.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { tools } from "@packages/acme-tools";
import { describe, expect, it } from "vitest";

describe("the committed manifest", () => {
  it("is exactly what the server lists to a member", async () => {
    const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
    await createServer("token", "https://api.example.com").connect(serverSide);
    const client = new Client({ name: "test", version: "0" });
    await client.connect(clientSide);
    const listed = (await client.listTools()).tools.map((tool) => tool.name);
    const declared = tools()
      .filter((tool) => tool.who_may_call.includes("member"))
      .map((tool) => tool.name);
    expect(listed).toEqual(declared);
  });
});
