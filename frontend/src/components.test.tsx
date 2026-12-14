import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PlanForm } from "./PlanForm";
import { PlaceNotes } from "./Drawer";
import { demoPlan, demoEdit } from "./model";
import { DiffView } from "./DiffView";
import { Timeline } from "./Timeline";
import App from "./App";
import { EditForm } from "./EditForm";
import { api } from "./api";
vi.mock("./Map", () => ({
  TravelMap: () => <div>Map list alternative available</div>,
}));
afterEach(() => vi.unstubAllGlobals());
it("names the removed visit in the recorded diff rather than showing only counts", () => {
  const before = demoPlan();
  const changed = demoEdit();
  const removed = before.days
    .flatMap((d) => d.items)
    .find((i) => i.id === changed.diff.removed_item_ids[0])!;
  render(
    <DiffView diff={changed.diff} before={before} after={changed.snapshot} />,
  );
  expect(screen.getByText(removed.name)).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Removed" })).toBeInTheDocument();
});
it("requires explicit estimate consent and converts GBP to integer pence", () => {
  const submit = vi.fn();
  render(
    <PlanForm
      city="london-id"
      query="architecture"
      busy={false}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("Total trip budget (£)"), {
    target: { value: "42.35" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: /Build a London proposal/ }),
  );
  expect(submit).toHaveBeenCalledTimes(1);
  expect(submit.mock.calls[0][0].constraints).toMatchObject({
    budget_pence: 4235,
    allow_estimated_walking: false,
    adults: 1,
  });
  fireEvent.click(screen.getByLabelText(/Allow estimated walking connections/));
  fireEvent.click(
    screen.getByRole("button", { name: /Build a London proposal/ }),
  );
  expect(submit.mock.calls[1][0].constraints.allow_estimated_walking).toBe(
    true,
  );
});
it("rejects a reversed daily window instead of calling the planner", () => {
  const submit = vi.fn();
  render(
    <PlanForm
      city="london-id"
      query="history"
      busy={false}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("Day ends"), {
    target: { value: "08:00" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: /Build a London proposal/ }),
  );
  expect(screen.getByRole("alert")).toHaveTextContent("later");
  expect(submit).not.toHaveBeenCalled();
});
it("shows unknown ticket inventory and renders hostile source text as text", () => {
  render(
    <PlaceNotes
      place={{
        id: "test",
        name: "test",
        category: "museum",
        latitude: 0,
        longitude: 0,
        sections: [{ text: "<script>stealCookies()</script>", citations: [] }],
        official_links: [],
        visiting_facts: { evidence: "unknown" },
        coverage: "cultural_knowledge_only",
      }}
    />,
  );
  expect(
    screen.getByText("<script>stealCookies()</script>"),
  ).toBeInTheDocument();
  expect(document.querySelector("script")).toBeNull();
  expect(screen.getByText("Ticket availability").nextSibling).toHaveTextContent(
    "Unknown",
  );
});
it("shares stable visit IDs with the accessible list selection", () => {
  const plan = demoPlan();
  const visit = plan.days[0].items.find((i) => i.kind === "visit")!;
  const select = vi.fn();
  render(
    <Timeline
      snapshot={plan}
      dayIndex={0}
      setDay={vi.fn()}
      selected={visit.id}
      onSelect={select}
      onDetails={vi.fn()}
      onEdit={vi.fn()}
      editable={false}
    />,
  );
  const button = screen.getByRole("button", { name: visit.name });
  expect(button).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(button);
  expect(select).toHaveBeenCalledWith(visit.id);
});
it("shows route provider attribution once per day", () => {
  const plan = demoPlan();
  const day = plan.days[0];
  const credit = "Powered by TfL Open Data";
  day.legs = day.legs.map((leg) => ({ ...leg, attribution: [credit] }));
  render(
    <Timeline
      snapshot={plan}
      dayIndex={0}
      setDay={vi.fn()}
      selected={null}
      onSelect={vi.fn()}
      onDetails={vi.fn()}
      onEdit={vi.fn()}
      editable={false}
    />,
  );
  expect(day.legs.length).toBeGreaterThan(0);
  expect(screen.getByText(`Travel times: ${credit}`)).toBeInTheDocument();
});
it("shows incomplete transit walking and counts provider-checked connections", () => {
  const plan = demoPlan();
  const day = plan.days[0];
  day.legs = day.legs.map((leg, index) => ({
    ...leg,
    mode: "transit",
    distance_m: null,
    evidence: index === 0 ? "provider_reported" : "estimated",
    segments: [],
  }));
  render(
    <Timeline
      snapshot={plan}
      dayIndex={0}
      setDay={vi.fn()}
      selected={null}
      onSelect={vi.fn()}
      onDetails={vi.fn()}
      onEdit={vi.fn()}
      editable={false}
    />,
  );
  expect(screen.getByText(/Walking distance incomplete/)).toHaveTextContent(
    `1/${day.legs.length} routes checked`,
  );
  expect(screen.queryByText(/km connecting walk/)).not.toBeInTheDocument();
});
it("opens static demo without making any API request", async () => {
  window.history.replaceState(null, "", "/?demo=1");
  const fetcher = vi.fn().mockRejectedValue(new TypeError("backend down"));
  vi.stubGlobal("fetch", fetcher);
  render(<App />);
  expect(
    await screen.findByRole("button", { name: "Play saved edit" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Play saved edit" }));
  expect(
    await screen.findByRole("button", { name: "Review changes" }),
  ).toBeInTheDocument();
  expect(fetcher).not.toHaveBeenCalled();
});
it("offers static demo on server outage instead of dropping a request into a paid fallback", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
  render(<App />);
  expect(
    await screen.findByRole("button", { name: "Open offline demo" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open offline demo" }));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Play saved edit" }),
    ).toBeInTheDocument(),
  );
});

it("submits a selected replacement only after explicit acceptance and retains the base revision", async () => {
  const plan = demoPlan();
  const visit = plan.days[0].items.find((i) => i.kind === "visit")!;
  // Synthetic UI-only option. It is never inserted into the production catalogue.
  const replacement = {
    id: "00000000-0000-0000-0000-000000009999",
    name: "SYNTHETIC UI replacement",
    category: "museum",
    latitude: 51.5,
    longitude: -0.12,
    country_code: "GB",
    coverage: "cultural_knowledge_only" as const,
    score: 1,
    evidence: [],
    wikidata_id: "Q9999",
  };
  const search = vi.spyOn(api, "places").mockResolvedValue({
    kind: "place",
    mode: "lexical_only",
    profile: null,
    results: [replacement],
    warnings: [],
    evidence_tokens: 0,
  });
  const apply = vi.fn();
  render(
    <EditForm
      edit={{
        base_revision: 7,
        day_id: plan.days[0].id,
        item_id: visit.id,
        action: "replace",
        reason: "Synthetic UI test",
        accept_provisional: false,
      }}
      snapshot={plan}
      busy={false}
      onApply={apply}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Find alternatives" }));
  await screen.findByText("SYNTHETIC UI replacement");
  fireEvent.click(screen.getByRole("radio"));
  expect(screen.getByRole("button", { name: "Apply replace" })).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/I accept that this edit/));
  fireEvent.click(screen.getByRole("button", { name: "Apply replace" }));
  expect(apply.mock.calls[0][0]).toMatchObject({
    base_revision: 7,
    item_id: visit.id,
    replacement_place_id: replacement.id,
    accept_provisional: true,
  });
  expect(search.mock.calls[0][2]).toContain(visit.place_id);
});
