import {
  cleanup,
  render,
  screen,
  waitFor,
  fireEvent,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TurnstileCheck } from "./TurnstileCheck";

afterEach(() => {
  cleanup();
  delete window.turnstile;
  vi.restoreAllMocks();
});
function setup() {
  const widget = {
    render: vi.fn().mockReturnValue("widget-id"),
    remove: vi.fn(),
    reset: vi.fn(),
  };
  window.turnstile = widget;
  const onToken = vi.fn();
  const view = render(
    <TurnstileCheck siteKey="synthetic-public-key" onToken={onToken} />,
  );
  return { widget, onToken, view };
}
describe("Live AI verification", () => {
  it("uses the fixed action, clears expired proofs and removes the widget", async () => {
    const { widget, onToken, view } = setup();
    await waitFor(() => expect(widget.render).toHaveBeenCalledOnce());
    const options = widget.render.mock.calls[0][1];
    expect(options.sitekey).toBe("synthetic-public-key");
    expect(options.action).toBe("live_ai");
    options.callback("synthetic-proof");
    expect(onToken).toHaveBeenLastCalledWith("synthetic-proof");
    options["expired-callback"]();
    expect(onToken).toHaveBeenLastCalledWith("");
    view.unmount();
    expect(widget.remove).toHaveBeenCalledWith("widget-id");
    options.callback("late-proof");
    expect(onToken).toHaveBeenLastCalledWith("");
  });
  it("fails closed on widget errors and allows a fresh challenge", async () => {
    const { widget, onToken } = setup();
    await waitFor(() => expect(widget.render).toHaveBeenCalledOnce());
    widget.render.mock.calls[0][1]["error-callback"]();
    await screen.findByText(/Security verification is unavailable/);
    expect(onToken).toHaveBeenLastCalledWith("");
    fireEvent.click(screen.getByRole("button", { name: "Retry verification" }));
    await waitFor(() => expect(widget.render).toHaveBeenCalledTimes(2));
    expect(widget.remove).toHaveBeenCalledWith("widget-id");
  });
  it("loads only the fixed script when mounted and handles script failure", async () => {
    const onToken = vi.fn();
    render(<TurnstileCheck siteKey="synthetic-public-key" onToken={onToken} />);
    const script = document.querySelector<HTMLScriptElement>(
      'script[src^="https://challenges.cloudflare.com/"]',
    );
    expect(script?.src).toBe(
      "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit",
    );
    fireEvent.error(script!);
    await screen.findByText(/Security verification is unavailable/);
    expect(onToken).toHaveBeenLastCalledWith("");
  });
});
