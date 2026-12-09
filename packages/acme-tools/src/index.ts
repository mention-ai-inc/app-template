import manifest from "../manifest.json" with { type: "json" };

export const ROLES = ["admin", "member"] as const;

export type Role = (typeof ROLES)[number];

export interface InputSchema {
  type: "object";
  properties: Record<string, object>;
  required: string[];
}

export interface ManifestTool {
  name: string;
  description: string;
  input_schema: InputSchema;
  who_may_call: Role[];
  asks_first: boolean;
  withheld_words: boolean;
  service: string;
  method: string;
  path: string;
  path_params: string[];
  query_params: string[];
  body_fields: string[];
}

export interface ConfirmationPreview {
  preview: Record<string, unknown>;
  confirmation: string;
}

export interface ToolRequest {
  method: string;
  path: string;
  body?: Record<string, unknown>;
}

export class ManifestError extends Error {
  override name = "ManifestError";
}

const FAILED = "The tool failed.";

const STRING_LIST_FIELDS = [
  "path_params",
  "query_params",
  "body_fields",
] as const;
const STRING_FIELDS = [
  "name",
  "description",
  "service",
  "method",
  "path",
] as const;
const BOOLEAN_FIELDS = ["asks_first", "withheld_words"] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isStringList(value: unknown): value is string[] {
  return (
    Array.isArray(value) && value.every((item) => typeof item === "string")
  );
}

function isRole(value: unknown): value is Role {
  return ROLES.some((role) => role === value);
}

function parseInputSchema(value: unknown, where: string): InputSchema {
  if (
    !isRecord(value) ||
    value.type !== "object" ||
    !isRecord(value.properties) ||
    !Object.values(value.properties).every(isRecord) ||
    !isStringList(value.required)
  ) {
    throw new ManifestError(
      `${where} has an input_schema that is not an object schema`,
    );
  }
  const properties = value.properties as Record<string, object>;
  const missing = value.required.filter((name) => !(name in properties));
  if (missing.length > 0) {
    throw new ManifestError(
      `${where} requires ${missing.join(", ")}, which its input_schema does not define`,
    );
  }
  return { type: "object", properties, required: value.required };
}

function parseTool(value: unknown, index: number): ManifestTool {
  const where = `Tool ${index}`;
  if (!isRecord(value)) {
    throw new ManifestError(`${where} is not an object`);
  }
  for (const field of STRING_FIELDS) {
    if (typeof value[field] !== "string" || value[field] === "") {
      throw new ManifestError(`${where} has no ${field}`);
    }
  }
  for (const field of BOOLEAN_FIELDS) {
    if (typeof value[field] !== "boolean") {
      throw new ManifestError(`${where} has no ${field} flag`);
    }
  }
  for (const field of STRING_LIST_FIELDS) {
    if (!isStringList(value[field])) {
      throw new ManifestError(`${where} has no ${field} list`);
    }
  }
  const whoMayCall = value.who_may_call;
  if (
    !Array.isArray(whoMayCall) ||
    whoMayCall.length === 0 ||
    !whoMayCall.every(isRole)
  ) {
    throw new ManifestError(`${where} names no one who may call it`);
  }
  const tool = value as unknown as ManifestTool;
  return {
    name: tool.name,
    description: tool.description,
    input_schema: parseInputSchema(value.input_schema, where),
    who_may_call: whoMayCall,
    asks_first: tool.asks_first,
    withheld_words: tool.withheld_words,
    service: tool.service,
    method: tool.method,
    path: tool.path,
    path_params: tool.path_params,
    query_params: tool.query_params,
    body_fields: tool.body_fields,
  };
}

export function parseManifest(value: unknown): ManifestTool[] {
  if (!isRecord(value) || !Array.isArray(value.tools)) {
    throw new ManifestError("The tool manifest has no tools list");
  }
  const parsed = value.tools.map(parseTool);
  const names = parsed.map((tool) => tool.name);
  const duplicates = names.filter(
    (name, index) => names.indexOf(name) !== index,
  );
  if (duplicates.length > 0) {
    throw new ManifestError(
      `The tool manifest names ${duplicates.join(", ")} twice`,
    );
  }
  return parsed;
}

const TOOLS = parseManifest(manifest);

export function tools(): ManifestTool[] {
  return TOOLS;
}

export function toolsFor(role: Role): ManifestTool[] {
  return TOOLS.filter((tool) => tool.who_may_call.includes(role));
}

export function findTool(name: string): ManifestTool | undefined {
  return TOOLS.find((tool) => tool.name === name);
}

export function buildRequest(
  tool: ManifestTool,
  args: Record<string, unknown>,
): ToolRequest | string {
  let path = tool.path;
  for (const name of tool.path_params) {
    const value = args[name];
    if (value === undefined || value === null) {
      return `The tool input is missing ${name}.`;
    }
    path = path.replace(`{${name}}`, encodeURIComponent(String(value)));
  }
  const query = new URLSearchParams();
  for (const name of tool.query_params) {
    const value = args[name];
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== undefined && item !== null) {
        query.append(name, String(item));
      }
    }
  }
  if (query.size > 0) {
    path = `${path}?${query}`;
  }
  if (tool.body_fields.length === 0) {
    return { method: tool.method, path };
  }
  const body = Object.fromEntries(
    tool.body_fields
      .filter((name) => args[name] !== undefined)
      .map((name) => [name, args[name]]),
  );
  return { method: tool.method, path, body };
}

export function refusal(text: string): string {
  try {
    const detail: unknown = JSON.parse(text)?.detail;
    if (detail) {
      return typeof detail === "string" ? detail : JSON.stringify(detail);
    }
  } catch {
    return text || FAILED;
  }
  return text || FAILED;
}

export function isPreview(data: unknown): data is ConfirmationPreview {
  return (
    isRecord(data) &&
    typeof data.confirmation === "string" &&
    isRecord(data.preview)
  );
}
