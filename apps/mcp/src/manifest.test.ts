import { createServer } from "@/server.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { ROLES, tools, type Role } from "@packages/acme-tools";
import { describe, expect, it } from "vitest";

const ORG_ROLES: Record<Role, string> = {
  admin: "org:admin",
  member: "org:member",
};

function tokenFor(role: Role): string {
  const payload = Buffer.from(
    JSON.stringify({ org_role: ORG_ROLES[role] }),
  ).toString("base64url");
  return `header.${payload}.signature`;
}

async function connect(role: Role): Promise<Client> {
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  await createServer(tokenFor(role), "https://api.example.com").connect(
    serverSide,
  );
  const client = new Client({ name: "test", version: "0" });
  await client.connect(clientSide);
  return client;
}

describe("the committed manifest", () => {
  it.each(ROLES)(
    "is exactly what the server lists to the %s role",
    async (role) => {
      const client = await connect(role);
      const listed = (await client.listTools()).tools.map((tool) => tool.name);
      const declared = tools()
        .filter((tool) => tool.who_may_call.includes(role))
        .map((tool) => tool.name);
      expect(listed).toEqual(declared);
    },
  );

  it.each(ROLES)(
    "gives the %s role every tool with hints from its method and whether it asks first",
    async (role) => {
      const client = await connect(role);
      const hints = Object.fromEntries(
        (await client.listTools()).tools.map((tool) => [
          tool.name,
          tool.annotations,
        ]),
      );
      const expected = Object.fromEntries(
        tools()
          .filter((tool) => tool.who_may_call.includes(role))
          .map((tool) => [
            tool.name,
            {
              readOnlyHint: tool.method === "GET",
              destructiveHint: tool.asks_first,
            },
          ]),
      );
      expect(hints).toEqual(expected);
    },
  );
});
