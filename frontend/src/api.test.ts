import { afterEach, describe, expect, it, vi } from "vitest";
import { Api, ApiError, errorMessage } from "./api";
import type { Place } from "./types";
afterEach(() => vi.unstubAllGlobals());
describe("Owned request boundary", () => {
  it("reads generated place-detail fields without a generic envelope cast", async () => {
    const place: Place = {
      id: "00000000-0000-0000-0000-000000000001",
      name: "Synthetic museum",
      latitude: 51,
      longitude: 0,
      category: "museum",
      sections: [],
      official_links: [],
      visiting_facts: { evidence: "unknown", value: null },
      coverage: "cultural_knowledge_only",
    };
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(
            JSON.stringify({ status: "ok", data: { places: [place] } }),
          ),
        ),
    );
    expect(await new Api().details(place.id)).toEqual(place);
  });
  it("rejects missing detail data with an explicit contract error", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(JSON.stringify({ status: "ok", data: null })),
        ),
    );
    await expect(
      new Api().details("00000000-0000-0000-0000-000000000001"),
    ).rejects.toMatchObject({ status: 502, code: "INVALID_TOOL_RESULT" });
  });
  it("keeps CSRF in memory and sends the same supplied idempotency key on retry", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ csrf_token: "private-test-token" })),
      )
      .mockImplementation(
        async () => new Response(JSON.stringify({ revision: 1 })),
      );
    vi.stubGlobal("fetch", fetcher);
    const client = new Api();
    await client.session();
    await client.save("proposal", true, "stable-save-key");
    await client.save("proposal", true, "stable-save-key");
    expect(fetcher.mock.calls[1][1].headers["X-CSRF-Token"]).toBe(
      "private-test-token",
    );
    expect(JSON.parse(fetcher.mock.calls[1][1].body).idempotency_key).toBe(
      "stable-save-key",
    );
    expect(fetcher.mock.calls[2][1].body).toBe(fetcher.mock.calls[1][1].body);
    expect(fetcher.mock.calls[1][1].credentials).toBe("same-origin");
    expect(localStorage.length).toBe(0);
  });
  it("does not automatically resubmit a failed write", async () => {
    const fetcher = vi.fn().mockRejectedValue(new TypeError("offline"));
    vi.stubGlobal("fetch", fetcher);
    await expect(new Api().save("proposal", true, "one-key")).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("sends the proof only as a live submission header, never in the stored body", async () => {
    const fetcher = vi
      .fn()
      .mockImplementation(
        async () => new Response(JSON.stringify({ run_id: "synthetic-run" })),
      );
    vi.stubGlobal("fetch", fetcher);
    const client = new Api();
    const live = {
      message: "synthetic",
      mode: "live" as const,
      task: "auto" as const,
      allow_estimated_walking: false,
      accept_provisional: false,
    };
    await client.submit("conversation", live, "stable-key", "synthetic-proof");
    expect(fetcher.mock.calls[0][1].headers["X-Turnstile-Token"]).toBe(
      "synthetic-proof",
    );
    expect(fetcher.mock.calls[0][1].body).not.toContain("synthetic-proof");
    await client.submit(
      "conversation",
      { ...live, mode: "local" },
      "local-key",
      "discard-proof",
    );
    expect(
      fetcher.mock.calls[1][1].headers["X-Turnstile-Token"],
    ).toBeUndefined();
    expect(localStorage.length).toBe(0);
  });
  it("fails closed on an arbitrary URL", async () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    await expect(new Api().request("https://evil.test")).rejects.toThrow(
      "Invalid API path",
    );
    expect(fetcher).not.toHaveBeenCalled();
  });
  it.each([
    [401, "UNAUTHENTICATED", "session"],
    [403, "FORBIDDEN", "session"],
    [409, "REVISION_CONFLICT", "another tab"],
    [429, "DAY_LIMIT", "limit"],
    [503, "PROVIDER_DENIED", "unavailable"],
  ])(
    "explains a %s boundary without claiming success",
    (status, code, message) => {
      expect(
        errorMessage(new ApiError(Number(status), String(code))),
      ).toContain(message);
    },
  );
});
