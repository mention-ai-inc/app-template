import {
  buildRequest,
  findTool,
  isPreview,
  refusal,
} from "@packages/acme-tools";

export type ToolOutcome =
  | { kind: "done"; data: unknown; text: string }
  | {
      kind: "asks_first";
      preview: Record<string, unknown>;
      confirmation: string;
      text: string;
    }
  | { kind: "refused"; status: number; detail: string };

export interface ToolCallerConfig {
  baseUrl: string;
  getToken: () => Promise<string | null>;
  fetch?: typeof fetch;
}

export interface ToolCallOptions {
  idempotencyKey?: string;
}

export interface ToolCaller {
  call: (
    name: string,
    input: Record<string, unknown>,
    options?: ToolCallOptions,
  ) => Promise<ToolOutcome>;
}

export const IDEMPOTENCY_KEY_HEADER = "Idempotency-Key";
const DONE = "Done.";
const NOT_SIGNED_IN = "Could not get auth token";

export async function memberToken(
  getToken: () => Promise<string | null>,
): Promise<string> {
  const token = await getToken();
  if (!token) {
    throw new Error(NOT_SIGNED_IN);
  }
  return token;
}

export function createToolCaller(config: ToolCallerConfig): ToolCaller {
  const fetchImpl = config.fetch ?? ((...args) => globalThis.fetch(...args));

  async function request(
    token: string,
    method: string,
    path: string,
    body?: Record<string, unknown>,
    idempotencyKey?: string,
  ): Promise<Response> {
    return fetchImpl(`${config.baseUrl}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
        ...(idempotencyKey === undefined || method === "GET"
          ? {}
          : { [IDEMPOTENCY_KEY_HEADER]: idempotencyKey }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  }

  async function call(
    name: string,
    input: Record<string, unknown>,
    options: ToolCallOptions = {},
  ): Promise<ToolOutcome> {
    const tool = findTool(name);
    if (tool === undefined) {
      return {
        kind: "refused",
        status: 404,
        detail: `There is no tool named ${name}.`,
      };
    }
    const built = buildRequest(tool, input);
    if (typeof built === "string") {
      return { kind: "refused", status: 422, detail: built };
    }
    const token = await memberToken(config.getToken);
    const response = await request(
      token,
      built.method,
      built.path,
      built.body,
      options.idempotencyKey,
    );
    const text = await response.text();
    if (!response.ok) {
      return {
        kind: "refused",
        status: response.status,
        detail: refusal(text),
      };
    }
    const data = parsed(text);
    if (tool.asks_first && isPreview(data)) {
      return {
        kind: "asks_first",
        preview: data.preview,
        confirmation: data.confirmation,
        text,
      };
    }
    return { kind: "done", data, text: text || DONE };
  }

  return { call };
}

function parsed(text: string): unknown {
  try {
    return text ? JSON.parse(text) : null;
  } catch {
    return text;
  }
}
