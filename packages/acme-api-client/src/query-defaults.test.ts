import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { QUERY_DEFAULTS } from "./query-defaults";

function settled<TData, TKey extends readonly unknown[]>(
  observer: QueryObserver<TData, Error, TData, TData, TKey>,
): Promise<void> {
  return new Promise((resolve) => {
    const stop = observer.subscribe((result) => {
      if (result.fetchStatus === "idle" && result.status !== "pending") {
        stop();
        resolve();
      }
    });
  });
}

describe("QUERY_DEFAULTS", () => {
  it("does not fetch a query that failed with 404 again when another screen mounts it", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: QUERY_DEFAULTS },
    });
    let fetches = 0;
    const options = {
      queryKey: ["get", "/rest/notes/notes"],
      queryFn: () => {
        fetches += 1;
        return Promise.reject(
          new ApiError("Note not found", {
            status_code: 404,
            detail: "Note not found",
          }),
        );
      },
    };

    const first = new QueryObserver(client, options);
    await settled(first);
    const second = new QueryObserver(client, options);
    const stop = second.subscribe(() => undefined);
    await new Promise((resolve) => setTimeout(resolve, 10));
    stop();

    expect(fetches).toBe(1);
    expect(second.getCurrentResult().status).toBe("error");
  });

  it("retries a server error", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { ...QUERY_DEFAULTS, retryDelay: 0 } },
    });
    let fetches = 0;
    const observer = new QueryObserver(client, {
      queryKey: ["get", "/rest/notes/notes"],
      queryFn: () => {
        fetches += 1;
        return Promise.reject(
          new ApiError("Down", { status_code: 503, detail: "Down" }),
        );
      },
    });
    await settled(observer);

    expect(fetches).toBe(4);
  });
});
