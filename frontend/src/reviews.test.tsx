import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { MutationReviewPanel } from "./MutationReviewPanel";
import { demoEdit, demoPlan } from "./model";
import type { Review } from "./types";

const id = "00000000-0000-0000-0000-000000000001";
function pending(): Review {
  const edit = demoEdit();
  return {
    id,
    run_id: null,
    tool: "generate_or_optimize_itinerary",
    action_hash: "a".repeat(64),
    status: "pending",
    expires_at: "2099-01-01T12:00:00Z",
    snapshot: edit.snapshot,
    before: demoPlan(),
    diff: edit.diff,
    result: null,
  };
}
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
describe("Exact mutation review", () => {
  it("shows the frozen diff and requires fresh provisional consent", async () => {
    const review = pending();
    vi.spyOn(api, "review").mockResolvedValue(review);
    const decided = vi
      .spyOn(api, "decideReview")
      .mockResolvedValue({ ...review, status: "applied" });
    const resolved = vi.fn();
    render(
      <MutationReviewPanel id={id} onResolved={resolved} onDismiss={vi.fn()} />,
    );
    const button = await screen.findByRole("button", {
      name: "Approve this exact change",
    });
    expect(button).toBeDisabled();
    const removed = review
      .before!.days.flatMap((d) => d.items)
      .find((i) => i.id === review.diff!.removed_item_ids[0])!;
    expect(screen.getByText(removed.name)).toBeVisible();
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(button);
    expect(decided).toHaveBeenCalledExactlyOnceWith(id, {
      action_hash: review.action_hash,
      approved: true,
      accept_provisional: true,
    });
    expect(resolved).toHaveBeenCalledOnce();
  });
  it("allows rejecting without granting provisional consent", async () => {
    const review = pending();
    vi.spyOn(api, "review").mockResolvedValue(review);
    const decided = vi
      .spyOn(api, "decideReview")
      .mockResolvedValue({ ...review, status: "rejected" });
    render(
      <MutationReviewPanel id={id} onResolved={vi.fn()} onDismiss={vi.fn()} />,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Reject this change" }),
    );
    expect(decided).toHaveBeenCalledExactlyOnceWith(id, {
      action_hash: review.action_hash,
      approved: false,
      accept_provisional: false,
    });
  });
  it("does not offer an expired approval", async () => {
    vi.spyOn(api, "review").mockResolvedValue({
      ...pending(),
      status: "expired",
    });
    const decided = vi.spyOn(api, "decideReview");
    render(
      <MutationReviewPanel id={id} onResolved={vi.fn()} onDismiss={vi.fn()} />,
    );
    await screen.findByRole("button", { name: "Dismiss review" });
    expect(
      screen.queryByRole("button", { name: "Approve this exact change" }),
    ).not.toBeInTheDocument();
    expect(decided).not.toHaveBeenCalled();
  });
  it("rechecks a dropped response without automatically repeating the write", async () => {
    const review = pending();
    vi.spyOn(api, "review")
      .mockResolvedValueOnce(review)
      .mockResolvedValue({
        ...review,
        status: "applied",
        result: {
          id: review.snapshot.trip_id!,
          revision: 2,
          snapshot: review.snapshot,
          diff: review.diff,
        },
      });
    const decided = vi
      .spyOn(api, "decideReview")
      .mockRejectedValue(new TypeError("offline"));
    const resolved = vi.fn();
    render(
      <MutationReviewPanel id={id} onResolved={resolved} onDismiss={vi.fn()} />,
    );
    await screen.findByRole("button", { name: "Approve this exact change" });
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(
      screen.getByRole("button", { name: "Approve this exact change" }),
    );
    const load = await screen.findByRole("button", {
      name: "Load reviewed revision",
    });
    expect(decided).toHaveBeenCalledTimes(1);
    expect(resolved).not.toHaveBeenCalled();
    await userEvent.click(load);
    expect(resolved).toHaveBeenCalledOnce();
  });
  it("lets a new or expired session dismiss an inaccessible review", async () => {
    vi.spyOn(api, "review").mockRejectedValue(new ApiError(404, "NOT_FOUND"));
    const dismissed = vi.fn();
    const decided = vi.spyOn(api, "decideReview");
    render(
      <MutationReviewPanel
        id={id}
        onResolved={vi.fn()}
        onDismiss={dismissed}
      />,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Dismiss unavailable review" }),
    );
    expect(dismissed).toHaveBeenCalledOnce();
    expect(decided).not.toHaveBeenCalled();
  });
});
