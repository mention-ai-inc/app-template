import {
  buildRequest,
  findTool,
  isPreview,
  refusal,
  toolsFor,
  type ManifestTool,
  type Role,
  type ToolRequest,
} from "@packages/acme-tools";
import type { CallToolResult, Tool } from "@modelcontextprotocol/sdk/types.js";
import { randomUUID } from "node:crypto";

export const IDEMPOTENCY_KEY_HEADER = "Idempotency-Key";

const WITHHELD = "[withheld]";

const DONE = "Done.";

export interface Caller {
  apiUrl: string;
  token: string;
  role: Role;
}

export interface ToolCallRecord {
  tool: string;
  status: number | null;
  arguments: Record<string, unknown> | typeof WITHHELD;
}

export type ToolCallLog = (record: ToolCallRecord) => void;

export function logToolCall(record: ToolCallRecord): void {
  console.log(JSON.stringify({ message: "tool call", ...record }));
}

function declaration(tool: ManifestTool): Tool {
  return {
    name: tool.name,
    description: tool.description,
    inputSchema: { ...tool.input_schema },
    annotations: {
      readOnlyHint: tool.method === "GET",
      destructiveHint: tool.asks_first,
    },
  };
}

export function offered(role: Role): Tool[] {
  return toolsFor(role).map(declaration);
}

function result(text: string, isError = false): CallToolResult {
  return { content: [{ type: "text", text }], isError };
}

async function send(
  { apiUrl, token }: Caller,
  request: ToolRequest,
): Promise<Response> {
  return fetch(new URL(request.path, apiUrl), {
    method: request.method,
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      ...(request.method === "GET"
        ? {}
        : { [IDEMPOTENCY_KEY_HEADER]: randomUUID() }),
    },
    body: request.body === undefined ? undefined : JSON.stringify(request.body),
  });
}

function answered(tool: ManifestTool, text: string): string {
  if (!text || text === "null") {
    return DONE;
  }
  if (!tool.asks_first) {
    return text;
  }
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return text;
  }
  if (!isPreview(data)) {
    return text;
  }
  return `${JSON.stringify(data.preview)}\n\nNothing has changed yet. To go ahead, call ${tool.name} again with the same input and confirmation set to "${data.confirmation}".`;
}

export async function callTool(
  name: string,
  args: Record<string, unknown>,
  caller: Caller,
  log: ToolCallLog = logToolCall,
): Promise<CallToolResult> {
  const tool = findTool(name);
  if (tool === undefined || !tool.who_may_call.includes(caller.role)) {
    return result(`There is no tool named ${name} for this member.`, true);
  }
  const record = (status: number | null): ToolCallRecord => ({
    tool: name,
    status,
    arguments: tool.withheld_words ? WITHHELD : args,
  });
  const request = buildRequest(tool, args);
  if (typeof request === "string") {
    log(record(null));
    return result(request, true);
  }
  let response: Response;
  try {
    response = await send(caller, request);
  } catch (error) {
    log(record(null));
    return result(
      error instanceof Error ? error.message : "The tool failed.",
      true,
    );
  }
  log(record(response.status));
  const text = await response.text();
  if (!response.ok) {
    return result(refusal(text), true);
  }
  return result(answered(tool, text));
}
