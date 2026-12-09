import type { DefaultOptions } from "@tanstack/react-query";
import { isAPIError } from "./client";

function isClientError(error: unknown): boolean {
  if (!isAPIError(error)) return false;
  const status = error.apiError.status_code;
  return status >= 400 && status < 500;
}

export const QUERY_DEFAULTS = {
  retry: (failureCount: number, error: unknown) =>
    !isClientError(error) && failureCount < 3,
  retryOnMount: false,
} satisfies DefaultOptions["queries"];
