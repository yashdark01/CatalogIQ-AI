import { configureStore } from "@reduxjs/toolkit";
import { afterEach, describe, expect, it, vi } from "vitest";
import authReducer from "@/store/authSlice";
import { catalogApi } from "@/store/catalogApi";

function makeTestStore() {
  return configureStore({
    reducer: {
      auth: authReducer,
      [catalogApi.reducerPath]: catalogApi.reducer,
    },
    middleware: (getDefaultMiddleware) =>
      getDefaultMiddleware().concat(catalogApi.middleware),
  });
}

function stubRelativeFetch(fetchImpl: typeof fetch) {
  const OriginalRequest = globalThis.Request;
  class RelativeRequest extends OriginalRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      const normalized =
        typeof input === "string" && input.startsWith("/")
          ? `http://localhost${input}`
          : input;
      super(normalized, init);
    }
  }
  vi.stubGlobal("Request", RelativeRequest);
  vi.stubGlobal("fetch", fetchImpl);
}

describe("catalogApi RTK Query integration", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("unwraps API envelope for outbox visibility and replay mutations", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.endsWith("/admin/outbox")) {
        return new Response(
          JSON.stringify({
            data: {
              counts: { FAILED: 1, PENDING: 0 },
              oldest_pending_seconds: 0,
              events: [
                {
                  id: "evt-1",
                  aggregate_type: "import_process",
                  aggregate_id: "imp-1",
                  stream_key: "stream:imports",
                  status: "FAILED",
                  attempts: 10,
                  last_error: "Redis timeout",
                  created_at: "2026-12-06T00:00:00Z",
                },
              ],
            },
            request_id: "req-1",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/admin/outbox/evt-1/replay")) {
        return new Response(
          JSON.stringify({
            data: { replayed: true, id: "evt-1", status: "PENDING" },
            request_id: "req-2",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    });

    stubRelativeFetch(fetchMock as unknown as typeof fetch);
    const store = makeTestStore();

    const outboxRes = await store.dispatch(catalogApi.endpoints.getOutboxEvents.initiate());
    expect(outboxRes.data).toMatchObject({
      counts: { FAILED: 1, PENDING: 0 },
      events: [{ id: "evt-1", status: "FAILED" }],
    });

    const replayRes = await store.dispatch(
      catalogApi.endpoints.replayOutboxEvent.initiate("evt-1")
    );
    expect("data" in replayRes && replayRes.data).toEqual({
      replayed: true,
      id: "evt-1",
      status: "PENDING",
    });
  });

  it("surfaces 409 version conflict detail cleanly on review decisions", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({ detail: "Version conflict: refresh task" }),
        { status: 409, headers: { "Content-Type": "application/json" } }
      );
    });
    stubRelativeFetch(fetchMock as unknown as typeof fetch);
    const store = makeTestStore();

    const res = await store.dispatch(
      catalogApi.endpoints.decideReview.initiate({
        id: "rev-1",
        decision: "APPROVED",
        expected_version: 1,
      })
    );
    expect("error" in res).toBe(true);
    if ("error" in res) {
      expect(res.error).toMatchObject({
        status: 409,
        data: { detail: "Version conflict: refresh task" },
      });
    }
  });
});
