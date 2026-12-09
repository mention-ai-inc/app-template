import { roleOf } from "@/roles.js";
import { callTool, logToolCall, offered, type ToolCallLog } from "@/tools.js";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";

const INSTRUCTIONS =
  "Every tool acts as the signed-in member. A tool that changes something a person must confirm answers first with a preview and a confirmation token and changes nothing; show the person the preview, and call the tool again with the same input and that token as confirmation only once they agree.";

export function createServer(
  token: string,
  apiUrl: string,
  log: ToolCallLog = logToolCall,
): Server {
  const role = roleOf(token);
  const server = new Server(
    { name: "acme", version: "0.2.0" },
    { capabilities: { tools: {} }, instructions: INSTRUCTIONS },
  );
  server.setRequestHandler(ListToolsRequestSchema, async () => ({
    tools: offered(role),
  }));
  server.setRequestHandler(CallToolRequestSchema, async (request) =>
    callTool(
      request.params.name,
      request.params.arguments ?? {},
      { apiUrl, token, role },
      log,
    ),
  );
  return server;
}
