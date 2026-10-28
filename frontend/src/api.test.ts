import { afterEach, describe, expect, it, vi } from "vitest";
import { Api, ApiError, errorMessage } from "./api";
afterEach(() => vi.unstubAllGlobals());
describe("Owned request boundary", () => {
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
