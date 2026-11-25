import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LegalPage } from "./LegalPage";
import { DeleteData } from "./DeleteData";
import { UNCONFIGURED, sections } from "./legal";
import { api } from "./api";
afterEach(() => {
  vi.unstubAllGlobals();
  api.reset();
});
it("renders every legal page with navigation and no external requests", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  for (const page of ["privacy", "terms", "credits"] as const) {
    const { unmount } = render(<LegalPage page={page} />);
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument();
    for (const section of sections(page))
      expect(
        screen.getByRole("heading", { name: section.heading }),
      ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "← Back to the planner" }),
    ).toHaveAttribute("href", "/");
    unmount();
  }
  expect(fetcher).not.toHaveBeenCalled();
});
it("shows the unconfigured operator marker instead of inventing an identity", () => {
  render(<LegalPage page="privacy" />);
  expect(screen.getAllByText(new RegExp(UNCONFIGURED)).length).toBeGreaterThan(
    0,
  );
});
it("names every external recipient that the code can contact", () => {
  const text = JSON.stringify(sections("privacy"));
  for (const recipient of [
    "OpenStreetMap",
    "Wikimedia Commons",
    "Cloudflare",
    "Mistral",
    "Gemini",
    "Brave",
    "Tavily",
    "Geoapify",
    "openrouteservice",
    "backup storage provider",
  ])
    expect(text).toContain(recipient);
});
it("asks for confirmation, revokes the session with CSRF and clears stored ids", async () => {
  localStorage.setItem(
    "fieldtrip:ids:v1",
    JSON.stringify({ trip: "00000000-0000-0000-0000-000000000001" }),
  );
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ csrf_token: "private-test-token" })),
    )
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetcher);
  render(<DeleteData />);
  fireEvent.click(screen.getByRole("button", { name: "Delete my data" }));
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
  expect(await screen.findByRole("status")).toHaveTextContent(
    "erased within 24 hours",
  );
  const [path, init] = fetcher.mock.calls[1];
  expect(path).toBe("/api/v1/session");
  expect(init.method).toBe("DELETE");
  expect(init.headers["X-CSRF-Token"]).toBe("private-test-token");
  expect(localStorage.getItem("fieldtrip:ids:v1")).toBeNull();
});
it("keeps stored ids and reports the error when deletion fails", async () => {
  localStorage.setItem("fieldtrip:ids:v1", "{}");
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ csrf_token: "private-test-token" })),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ code: "UNAVAILABLE" }), { status: 503 }),
      ),
  );
  render(<DeleteData />);
  fireEvent.click(screen.getByRole("button", { name: "Delete my data" }));
  fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(localStorage.getItem("fieldtrip:ids:v1")).toBe("{}");
  expect(screen.getByRole("button", { name: "Yes, delete" })).toBeEnabled();
});
