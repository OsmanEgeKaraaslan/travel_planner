import { useEffect, useRef, useState } from "react";

type Widget = {
  render: (
    element: HTMLElement,
    options: {
      sitekey: string;
      action: string;
      callback: (token: string) => void;
      "expired-callback": () => void;
      "error-callback": () => void;
    },
  ) => string;
  remove: (id: string) => void;
  reset: (id: string) => void;
};
declare global {
  interface Window {
    turnstile?: Widget;
  }
}
let loading: Promise<Widget> | null = null;
function load(): Promise<Widget> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  if (loading) return loading;
  loading = new Promise<Widget>((resolve, reject) => {
    const script = document.createElement("script");
    script.src =
      "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    const timeout = window.setTimeout(() => {
      script.remove();
      reject(new Error("Verification unavailable"));
    }, 12000);
    script.onload = () => {
      window.clearTimeout(timeout);
      if (window.turnstile) resolve(window.turnstile);
      else {
        script.remove();
        reject(new Error("Verification unavailable"));
      }
    };
    script.onerror = () => {
      window.clearTimeout(timeout);
      script.remove();
      reject(new Error("Verification unavailable"));
    };
    document.head.appendChild(script);
  }).catch((error) => {
    loading = null;
    throw error;
  });
  return loading;
}

export function TurnstileCheck({
  siteKey,
  onToken,
}: {
  siteKey: string;
  onToken: (token: string) => void;
}) {
  const element = useRef<HTMLDivElement>(null);
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    let widget: string | undefined;
    let client: Widget | undefined;
    onToken("");
    setFailed(false);
    void load()
      .then((api) => {
        if (!active || !element.current) return;
        client = api;
        widget = api.render(element.current, {
          sitekey: siteKey,
          action: "live_ai",
          callback: (token) => {
            if (active) {
              onToken(token);
              setFailed(false);
            }
          },
          "expired-callback": () => {
            if (active) onToken("");
          },
          "error-callback": () => {
            if (active) {
              onToken("");
              setFailed(true);
            }
          },
        });
      })
      .catch(() => {
        if (active) {
          onToken("");
          setFailed(true);
        }
      });
    return () => {
      active = false;
      if (widget !== undefined) client?.remove(widget);
    };
  }, [siteKey, onToken, attempt]);
  return (
    <div aria-label="Live AI security check">
      <div ref={element} />
      {failed && (
        <p role="status">
          Security verification is unavailable.{" "}
          <button
            type="button"
            className="text-button"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Retry verification
          </button>{" "}
          You can still use local discovery.
        </p>
      )}
    </div>
  );
}
