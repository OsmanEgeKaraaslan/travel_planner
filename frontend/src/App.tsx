import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { FormEvent } from "react";
import { TurnstileCheck } from "./TurnstileCheck";
import { api, ApiError, errorMessage, uuid } from "./api";
import {
  demo,
  demoEdit,
  demoHits,
  demoInfeasible,
  demoPlan,
  foodWishesOf,
  ideasByDate,
  proposalIdOf,
  softStop,
  storyOf,
  remember,
  storageIds,
  visitingChecks,
} from "./model";
import type {
  Capabilities,
  Day,
  Diff,
  Edit,
  Generate,
  History,
  Hit,
  Item,
  MapPlace,
  Place,
  Proposal,
  Quota,
  Run,
  SearchReceipt,
  Snapshot,
  Trip,
  Turn,
} from "./types";
import { Drawer, Link, PlaceNotes, Sources } from "./Drawer";
import { EditForm } from "./EditForm";
import { Icon } from "./Icon";
import { PlanForm } from "./PlanForm";
import { Timeline } from "./Timeline";
import { RequestSummary } from "./RequestSummary";
import { DiffView } from "./DiffView";
import { MutationReviewPanel } from "./MutationReviewPanel";
import { DeleteData } from "./DeleteData";
const TravelMap = lazy(() =>
  import("./Map").then((module) => ({ default: module.TravelMap })),
);
const terminal = new Set([
  "completed",
  "partial",
  "failed",
  "cancelled",
  "interrupted",
]);
const hints = ["Military history", "Art & architecture", "Medieval London"];
const editWording =
  /^(?:(?:in|from|on) [^,.!?]+,\s*)?(?:(?:please|can you|could you|would you)\s+)*(?:remove|drop|delete|replace|swap|lock|move)\s+/i;
const preferenceWording =
  /\b(?:theme|interest|focus|budget|walking limit|time limit)\b/i;
const isVisitEdit = (text: string) =>
  editWording.test(text) &&
  !preferenceWording.test(text.split(/[.!?\n]/, 1)[0]);
const statusLabel: Record<string, string> = {
  validated: "Constraints checked",
  provisional: "Needs verification",
  infeasible: "Constraints conflict",
  needs_clarification: "More information needed",
};
type DrawerState =
  | { kind: "form" }
  | { kind: "place"; id: string }
  | { kind: "report" }
  | { kind: "diff" }
  | { kind: "edit"; edit: Edit }
  | { kind: "review"; id: string }
  | null;

export default function App() {
  const [demoMode, setDemoMode] = useState(
    new URLSearchParams(location.search).get("demo") === "1",
  );
  const [view, setView] = useState<"explore" | "plan">("explore");
  const [mobile, setMobile] = useState<"chat" | "plan" | "map">("plan");
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const [city, setCity] = useState<string | null>(null);
  const [kind, setKind] = useState<"place" | "destination">("place");
  const [hits, setHits] = useState<Hit[]>([]);
  const [query, setQuery] = useState("");
  const [activeQuery, setActiveQuery] = useState("Cultural London");
  const [history, setHistory] = useState<History | null>(null);
  const conversation = useRef<string | undefined>(storageIds().conversation);
  const [trip, setTrip] = useState<Trip | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  // Diets and cuisines from the live run that produced the shown proposal.
  // Optional things-to-do ideas from the same run, by plan date.
  const [chatLinked, setChatLinked] = useState(true);
  const [demoSnapshot, setDemoSnapshot] = useState<Snapshot | null>(null);
  const [diff, setDiff] = useState<Diff | null>(null);
  const [diffBase, setDiffBase] = useState<Snapshot | null>(null);
  const [accepted, setAccepted] = useState(false);
  const [dayIndex, setDayIndex] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [selectionVersion, setSelectionVersion] = useState(0);
  const selectPlace = useCallback((id: string) => {
    setSelected(id);
    setSelectionVersion((value) => value + 1);
  }, []);
  const [drawer, setDrawer] = useState<DrawerState>(() => {
    const id = storageIds().review;
    return !demoMode && id ? { kind: "review", id } : null;
  });
  const [pendingReview, setPendingReview] = useState<string | undefined>(
    storageIds().review,
  );
  const [place, setPlace] = useState<Place | null>(null);
  const [detailError, setDetailError] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState("");
  const [booting, setBooting] = useState(true);
  const [offline, setOffline] = useState(false);
  const [opBusy, setOpBusy] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [run, setRun] = useState<Run | null>(null);
  const [progress, setProgress] = useState("");
  const [cancelling, setCancelling] = useState(false);
  const [live, setLive] = useState(false);
  // Explicit, per-request user consent; the server rejects model-set estimates without it.
  const [liveEstimates, setLiveEstimates] = useState(false);
  const [turnstileToken, setTurnstileToken] = useState("");
  const [challenge, setChallenge] = useState(0);
  const [retryTurn, setRetryTurn] = useState(false);
  const [reconnect, setReconnect] = useState(0);
  const generation = useRef(0);
  const events = useRef<EventSource | null>(null);
  const pending = useRef<{ body: Turn; key: string } | null>(null);
  const saveKey = useRef(uuid());
  const editKey = useRef(uuid());
  const mounted = useRef(true);
  const mainPanel = useRef<HTMLElement>(null);
  const mobileNavigation = useRef<HTMLDivElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const snapshot = demoMode
    ? demoSnapshot
    : (proposal?.snapshot ?? trip?.snapshot ?? null);
  const evidence = snapshot?.presentation?.length
    ? snapshot
    : proposal && run && proposalIdOf(run) === proposal.id
      ? run
      : null;
  const story = evidence ? storyOf(evidence) : null;
  const food = evidence ? foodWishesOf(evidence) : undefined;
  const ideas = evidence ? ideasByDate(evidence) : {};
  const busy = opBusy || runBusy || booting;
  const canPlan = !!city && !!caps?.planning && !offline;
  // Local development may disable Turnstile; otherwise a site key is required.
  const needsProof = caps?.turnstile?.required_for_live !== false;
  const canLive =
    !!caps?.live_ai &&
    (!needsProof || !!caps?.turnstile?.site_key) &&
    !!quota?.live_enabled &&
    quota.live_turns_used < quota.live_turn_limit;
  const editing = !!(
    !demoMode &&
    chatLinked &&
    trip &&
    !proposal &&
    isVisitEdit(query.trim())
  );
  const requestLabel = demoMode
    ? "Filter saved places"
    : editing
      ? "Review itinerary edit"
      : live
        ? "Plan my trip"
        : "Search catalogue";

  const applyRun = useCallback((current: Run) => {
    const reviewId = current.result?.review_ids?.[0];
    if (reviewId) {
      remember("review", reviewId);
      setPendingReview(reviewId);
      setDrawer({ kind: "review", id: reviewId });
      setView("plan");
      setMobile("plan");
      setNotice(
        "A proposed change needs your review. Your saved itinerary has not changed.",
      );
      setError("");
      return;
    }
    const receipt = current.result?.results?.find(
      (r): r is SearchReceipt =>
        r.tool === "search_places" || r.tool === "search_destinations",
    );
    const response = receipt?.data;
    if (response && Array.isArray(response.results)) {
      setHits(response.results);
      setKind(receipt!.tool === "search_places" ? "place" : "destination");
      setView("explore");
      setSelected(null);
      setNotice(
        response.results.length
          ? `Found ${response.results.length} source-backed matches. Open a field note to inspect the evidence.`
          : "No supported matches. Try another interest; the search filters were kept.",
      );
    }
    if (current.status === "cancelled")
      setNotice(
        "Request cancelled. Any completed work remains in your conversation.",
      );
    if (current.status === "interrupted")
      setNotice(
        "This request was interrupted. It was not automatically replayed.",
      );
    if (current.status === "partial")
      setNotice(
        "Partial results: some requested checks could not finish. Only the available source-backed results are shown.",
      );
    if (softStop(current))
      setNotice(
        "Live AI stopped after enough steps. The results it found are shown.",
      );
    else if (current.status === "failed" || current.result?.code) {
      const code = current.result?.code ?? "UNAVAILABLE";
      setError(
        errorMessage(new ApiError(code.includes("LIMIT") ? 429 : 503, code)),
      );
    }
    const told = storyOf(current);
    const blocked = told?.needs.filter((n) => n.status === "not_applied") ?? [];
    const planningBlocked = current.result?.results?.some(
      (receipt) => receipt.data && "planning_block" in receipt.data,
    );
    if (planningBlocked && current.result?.summary)
      setNotice(current.result.summary);
    else if (!proposalIdOf(current) && blocked.length)
      setNotice(blocked.map((n) => `${n.need}: ${n.detail}`).join(" "));
    // Show an itinerary that a live run generated, like a form-built proposal.
    const planned = proposalIdOf(current);
    const token = generation.current;
    if (planned)
      api
        .proposal(planned)
        .then((result) => {
          if (generation.current !== token || !mounted.current) return;
          setProposal(result);
          setAccepted(false);
          saveKey.current = uuid();
          setView("plan");
          setMobile("plan");
          setDayIndex(0);
          setDiff(null);
          setSelected(null);
          setNotice(
            "Your itinerary is ready to review. Check the route coverage and any unresolved requirements.",
          );
        })
        .catch((e) => {
          if (generation.current === token && mounted.current)
            setError(errorMessage(e));
        });
  }, []);

  const watch = useCallback(
    (id: string, action = "Checking your request") => {
      const token = ++generation.current;
      events.current?.close();
      setRunBusy(true);
      setProgress("Checking saved request…");
      const stream = new EventSource(`/api/v1/runs/${id}/events`);
      events.current = stream;
      for (const stage of ["queued", "running", "tool_completed"])
        stream.addEventListener(stage, () => {
          if (token === generation.current && mounted.current)
            setProgress(
              stage === "tool_completed"
                ? "Sources retrieved; preparing results…"
                : stage === "queued"
                  ? "Request queued…"
                  : action + "…",
            );
        });
      stream.onerror = () => stream.close(); // Poll remains authoritative; no unbounded SSE reconnects.
      const started = Date.now();
      const poll = async () => {
        if (token !== generation.current || !mounted.current) return;
        try {
          const current = await api.run(id);
          if (token !== generation.current || !mounted.current) return;
          setRun((previous) =>
            previous?.id === id &&
            previous.cancel_requested &&
            !terminal.has(current.status)
              ? { ...current, cancel_requested: true }
              : current,
          );
          if (terminal.has(current.status)) {
            stream.close();
            if (document.activeElement === cancelButton.current) {
              const target = mainPanel.current?.getClientRects().length
                ? mainPanel.current
                : mobileNavigation.current?.querySelector<HTMLButtonElement>(
                    'button[aria-pressed="true"]',
                  );
              target?.focus({ preventScroll: true });
            }
            setRunBusy(false);
            remember("run");
            applyRun(current);
            if (conversation.current) {
              const history = await api.history(conversation.current);
              if (token === generation.current && mounted.current)
                setHistory(history);
            }
            void api
              .quota()
              .then(setQuota)
              .catch(() => undefined);
          } else if (Date.now() - started < 95000)
            window.setTimeout(() => {
              void poll();
            }, 900);
          else {
            stream.close();
            setRunBusy(false);
            setNotice(
              "The saved request can be checked again with Reconnect. It will not be submitted twice.",
            );
          }
        } catch (e) {
          if (token !== generation.current || !mounted.current) return;
          stream.close();
          setRunBusy(false);
          setError(errorMessage(e));
        }
      };
      void poll();
    },
    [applyRun],
  );

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      generation.current++;
      events.current?.close();
    };
  }, []);

  useEffect(() => {
    let ignore = false;
    setBooting(true);
    setError("");
    setOffline(false);
    setSelected(null);
    generation.current++;
    events.current?.close();
    setRunBusy(false);
    if (demoMode) {
      setHits(demoHits("place"));
      setDemoSnapshot(demoPlan());
      setActiveQuery("Saved cultural discoveries");
      setView("plan");
      setDayIndex(0);
      setDiff(null);
      setBooting(false);
      return;
    }
    async function boot() {
      try {
        await api.session();
        if (ignore) return;
        const [capabilities, destinations] = await Promise.all([
          api.capabilities(),
          api.destinations("London"),
        ]);
        if (ignore) return;
        setCaps(capabilities);
        const london = destinations.results.find(
          (h) => h.wikidata_id === "Q84",
        );
        setCity(london?.id ?? null);
        const ids = storageIds();
        conversation.current = ids.conversation;
        if (ids.trip) {
          try {
            const saved = await api.trip(ids.trip);
            if (!ignore) {
              setTrip(saved);
              setView("plan");
            }
          } catch (e) {
            if (!ignore) setError(errorMessage(e));
          }
        }
        if (ids.conversation) {
          try {
            const savedHistory = await api.history(ids.conversation);
            if (!ignore) {
              setHistory(savedHistory);
              const lastMessage = savedHistory.messages.at(-1);
              const last = lastMessage?.run_id;
              if (
                ids.run ||
                (last && (!ids.trip || lastMessage.role === "user"))
              )
                watch(ids.run ?? last!);
            }
          } catch (e) {
            if (!ignore) setError(errorMessage(e));
          }
        }
        if (london && !ids.conversation) {
          const response = await api.places("museum history", london.id);
          if (!ignore) setHits(response.results);
        }
        void api
          .quota()
          .then((value) => {
            if (!ignore) setQuota(value);
          })
          .catch(() => undefined);
      } catch (e) {
        if (!ignore) {
          setOffline(true);
          setError(errorMessage(e));
        }
      } finally {
        if (!ignore) setBooting(false);
      }
    }
    void boot();
    return () => {
      ignore = true;
      generation.current++;
      events.current?.close();
    };
  }, [demoMode, reconnect, watch]);

  useEffect(() => {
    if (drawer?.kind !== "place") return;
    let ignore = false;
    setPlace(null);
    setDetailError("");
    const currentHit = hits.find((h) => h.id === drawer.id);
    if (demoMode || (currentHit && currentHit.category === null)) {
      const hit =
        currentHit ??
        [...demoHits("place"), ...demoHits("destination")].find(
          (h) => h.id === drawer.id,
        );
      const candidate = demoSnapshot?.candidates.find(
        (c) => c.id === drawer.id,
      );
      setPlace({
        id: drawer.id,
        name: hit?.name ?? candidate?.name ?? "Saved cultural place",
        category:
          hit && hit.category === null
            ? "destination"
            : (hit?.category ?? candidate?.category ?? "cultural place"),
        latitude: hit?.latitude ?? candidate?.latitude ?? 0,
        longitude: hit?.longitude ?? candidate?.longitude ?? 0,
        sections:
          hit?.evidence.map((e) => ({
            text: e.text,
            citations: e.citations,
          })) ?? [],
        official_links: [],
        visiting_facts: { evidence: "unknown" },
        coverage: "cultural_knowledge_only",
      });
    } else
      void api
        .details(drawer.id)
        .then((result) => {
          if (!ignore) setPlace(result);
        })
        .catch((e) => {
          if (!ignore) setDetailError(errorMessage(e));
        });
    return () => {
      ignore = true;
    };
  }, [drawer, demoMode, demoSnapshot, hits]);

  const mapPlaces = useMemo<MapPlace[]>(() => {
    if (view === "plan" && snapshot) {
      return (snapshot.days[dayIndex]?.items ?? []).flatMap((item) => {
        const candidate = snapshot.candidates.find(
          (c) => c.id === item.place_id,
        );
        return candidate
          ? [
              {
                id: item.id,
                name: item.name,
                latitude: candidate.latitude,
                longitude: candidate.longitude,
              },
            ]
          : [];
      });
    }
    return hits.flatMap((hit) =>
      hit.latitude != null && hit.longitude != null
        ? [
            {
              id: hit.id,
              name: hit.name,
              latitude: hit.latitude,
              longitude: hit.longitude,
            },
          ]
        : [],
    );
  }, [view, snapshot, dayIndex, hits]);

  useEffect(() => {
    if (drawer?.kind !== "diff" || demoMode || !trip || !diff || diffBase)
      return;
    let ignore = false;
    void api
      .trip(trip.id, diff.base_revision)
      .then((previous) => {
        if (!ignore) setDiffBase(previous.snapshot);
      })
      .catch((e) => {
        if (!ignore) setError(errorMessage(e));
      });
    return () => {
      ignore = true;
    };
  }, [drawer, demoMode, trip, diff, diffBase]);

  function switchMode(value: boolean) {
    setDrawer(null);
    setError("");
    setNotice("");
    setProposal(null);
    setTrip(null);
    setHistory(null);
    setDemoMode(value);
    setLive(false);
    pending.current = null;
    setRetryTurn(false);
    setDiff(null);
    setDiffBase(null);
    const url = new URL(location.href);
    if (value) url.searchParams.set("demo", "1");
    else url.searchParams.delete("demo");
    window.history.replaceState(null, "", url);
  }
  function startNewTrip() {
    generation.current++;
    events.current?.close();
    conversation.current = undefined;
    remember("conversation");
    remember("run");
    remember("review");
    pending.current = null;
    setChatLinked(false);
    setHistory(null);
    setRun(null);
    setQuery("");
    setProposal(null);
    setError("");
    setNotice("");
    setPendingReview(undefined);
    setDrawer(null);
    setRetryTurn(false);
    setDiff(null);
    setDayIndex(0);
    setSelected(null);
    setView("explore");
    setMobile("chat");
  }

  async function send(event?: FormEvent, retry = false, suggestion?: string) {
    event?.preventDefault();
    const text = (suggestion ?? query).trim();
    if (!text && !retry) return;
    const activeItinerary =
      !demoMode && chatLinked && trip && !proposal
        ? { id: trip.id, revision: trip.revision }
        : undefined;
    const editing = !!activeItinerary && isVisitEdit(text);
    if (live && !canLive && !editing && !retry) {
      setError(
        "Live AI is unavailable or its quota is exhausted. Choose Search catalogue or open the saved demo.",
      );
      return;
    }
    setError("");
    setNotice("");
    setView("explore");
    setMobile("plan");
    if (demoMode) {
      const all = demoHits(kind);
      const matches = all.filter((h) =>
        `${h.name} ${h.evidence.map((e) => e.text).join(" ")}`
          .toLowerCase()
          .includes(text.toLowerCase()),
      );
      setHits(matches);
      setActiveQuery(text);
      setNotice(
        "Saved demo filter only. No model, live search or new plan was executed.",
      );
      return;
    }
    if (kind === "place" && !city && !editing) {
      setError(
        "London catalogue unavailable. Reconnect or try the saved demo.",
      );
      return;
    }
    setOpBusy(true);
    try {
      await api.session();
      if (!conversation.current) {
        const c = await api.conversation();
        conversation.current = c.id;
        remember("conversation", c.id);
      }
      if (!retry || !pending.current)
        pending.current = {
          key: uuid(),
          body: {
            message: text,
            allow_estimated_walking: live && !!caps?.live_ai && liveEstimates,
            accept_provisional: false,
            ...(activeItinerary && (editing || (live && caps?.live_ai))
              ? { active_itinerary: activeItinerary }
              : {}),
            mode: !editing && live && caps?.live_ai ? "live" : "local",
            task:
              editing || (live && caps?.live_ai)
                ? "auto"
                : kind === "place"
                  ? "search_places"
                  : "search_destinations",
            arguments:
              editing || (live && caps?.live_ai)
                ? {}
                : {
                    query: text,
                    limit: 6,
                    ...(kind === "place" ? { destination_id: city } : {}),
                  },
          },
        };
      if (pending.current.body.mode === "live" && needsProof && !turnstileToken)
        throw new ApiError(403, "TURNSTILE_REQUIRED");
      const submittedText = pending.current.body.message;
      const result = await api.submit(
        conversation.current,
        pending.current.body,
        pending.current.key,
        turnstileToken,
      );
      pending.current = null;
      setRetryTurn(false);
      setActiveQuery(submittedText || "Saved request");
      remember("run", result.run_id);
      setRun(null);
      watch(
        result.run_id,
        editing
          ? "Preparing your edit review"
          : live
            ? "Planning your trip"
            : "Searching the catalogue",
      );
      window.requestAnimationFrame(() =>
        mainPanel.current?.focus({ preventScroll: true }),
      );
      setQuery("");
      setHistory(await api.history(conversation.current));
    } catch (e) {
      setError(errorMessage(e));
      setRetryTurn(!!pending.current);
    } finally {
      setTurnstileToken("");
      setChallenge((value) => value + 1);
      setOpBusy(false);
    }
  }
  async function cancelRun() {
    if (!run || cancelling || run.cancel_requested) return;
    setCancelling(true);
    try {
      await api.cancel(run.id);
      setRun((current) =>
        current?.id === run.id && !terminal.has(current.status)
          ? { ...current, cancel_requested: true }
          : current,
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setCancelling(false);
    }
  }
  async function build(body: Generate) {
    setOpBusy(true);
    setError("");
    try {
      const result = await api.propose(body);
      setProposal(result);
      setAccepted(false);
      saveKey.current = uuid();
      setView("plan");
      setMobile("plan");
      setDayIndex(0);
      setDiff(null);
      setSelected(null);
      setDrawer(null);
      setNotice(
        "Proposal ready. Review the sources and unverified facts before saving.",
      );
      window.requestAnimationFrame(() => mainPanel.current?.focus());
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setOpBusy(false);
    }
  }
  async function save() {
    if (!proposal) return;
    setOpBusy(true);
    setError("");
    try {
      const result = await api.save(proposal.id, accepted, saveKey.current);
      setTrip(result);
      setChatLinked(true);
      setProposal(null);
      remember("trip", result.id);
      setNotice(
        "Saved to this browser session. Keep its cookie to retain access.",
      );
      window.requestAnimationFrame(() =>
        mainPanel.current?.focus({ preventScroll: true }),
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setOpBusy(false);
    }
  }
  function edit(
    action: Edit["action"],
    day: Day,
    item?: Item,
    direction?: number,
  ) {
    if (!trip) return;
    const order = day.items.filter((i) => i.kind === "visit").map((i) => i.id);
    if (action === "reorder" && item) {
      const index = order.indexOf(item.id);
      const next = index + (direction ?? 0);
      [order[index], order[next]] = [order[next], order[index]];
    }
    editKey.current = uuid();
    setError("");
    setDrawer({
      kind: "edit",
      edit: {
        base_revision: trip.revision,
        action,
        day_id: day.id,
        item_id: item?.id,
        reason: "User requested a narrow " + action,
        accept_provisional: false,
        ...(action === "reorder" ? { ordered_item_ids: order } : {}),
      },
    });
  }
  async function applyEdit(editRequest: Edit) {
    if (!trip) return;
    setOpBusy(true);
    setError("");
    setConflict(false);
    try {
      const result = await api.edit(trip.id, editRequest, editKey.current);
      setDiffBase(trip.snapshot);
      setTrip(result);
      setDiff(result.diff ?? null);
      setDrawer(null);
      setSelected(result.diff?.added_item_ids[0] ?? null);
      setNotice(
        "Change saved as revision " +
          result.revision +
          ". Other days are preserved.",
      );
    } catch (e) {
      setError(errorMessage(e));
      if (e instanceof ApiError && e.code === "REVISION_CONFLICT") {
        setConflict(true);
        setDrawer(null);
      }
    } finally {
      setOpBusy(false);
    }
  }
  async function previewEdit(editRequest: Edit) {
    if (!trip) return;
    setOpBusy(true);
    setError("");
    try {
      const review = await api.prepareReview({
        tool: "generate_or_optimize_itinerary",
        arguments: {
          action: "edit",
          itinerary_id: trip.id,
          edit: editRequest,
        },
      });
      remember("review", review.id);
      setPendingReview(review.id);
      setDrawer({ kind: "review", id: review.id });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setOpBusy(false);
    }
  }
  async function reloadLatest() {
    if (!trip) return;
    setOpBusy(true);
    try {
      const latest = await api.trip(trip.id);
      setTrip(latest);
      setChatLinked(true);
      setProposal(null);
      setConflict(false);
      setError("");
      setDiff(latest.diff ?? null);
      setDiffBase(null);
      setNotice("Latest saved revision loaded.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setOpBusy(false);
    }
  }

  return (
    <>
      <a
        className="skip-link"
        href="#workspace"
        onClick={(event) => {
          event.preventDefault();
          setMobile("plan");
          window.requestAnimationFrame(() => mainPanel.current?.focus());
        }}
      >
        Skip to your journey
      </a>
      <header className="app-header">
        <a
          className="brand"
          href="/"
          onClick={(e) => {
            e.preventDefault();
            setView("explore");
            setMobile("plan");
          }}
        >
          <span className="brand-mark">
            <Icon name="compass" size={28} />
          </span>
          <span>
            fieldtrip<small>CULTURAL JOURNEYS</small>
          </span>
        </a>
        <nav aria-label="Workspace">
          <button
            className={view === "explore" ? "nav-active" : ""}
            onClick={() => {
              setView("explore");
              setMobile("plan");
            }}
          >
            Discover
          </button>
          <button
            className={view === "plan" ? "nav-active" : ""}
            onClick={() => {
              if (trip && !proposal) setChatLinked(true);
              setView("plan");
              setMobile("plan");
            }}
          >
            Your itinerary{trip && <span className="nav-dot" />}
          </button>
        </nav>
        <div className="header-right">
          <span
            className={
              "connection-dot " +
              (demoMode ? "demo-dot" : offline ? "offline-dot" : "")
            }
          />
          <span className="connection-label">
            {demoMode
              ? "Saved demo"
              : offline
                ? "Service offline"
                : "Local planning"}
          </span>
          <button
            className="secondary small"
            disabled={opBusy || runBusy}
            onClick={() => switchMode(!demoMode)}
          >
            {demoMode ? "Back to local" : "Try the demo"}
            <Icon name="arrow" size={15} />
          </button>
        </div>
      </header>
      <div
        ref={mobileNavigation}
        className="mobile-tabs"
        role="group"
        aria-label="Mobile workspace"
      >
        {(["chat", "plan", "map"] as const).map((tab) => (
          <button
            key={tab}
            aria-pressed={mobile === tab}
            onClick={() => setMobile(tab)}
          >
            <Icon
              name={tab === "chat" ? "chat" : tab === "plan" ? "book" : "map"}
              size={17}
            />
            {tab === "chat" ? "Discover" : tab === "plan" ? "Journey" : "Map"}
          </button>
        ))}
      </div>
      <div
        className={
          runBusy ? "run-progress" : notice ? "workspace-notice" : "sr-only"
        }
      >
        {runBusy && <span className="spinner" aria-hidden="true" />}
        {!runBusy && notice && <Icon name="check" size={16} />}
        <span role="status" aria-atomic="true">
          {runBusy
            ? cancelling || run?.cancel_requested
              ? "Cancelling after the current step…"
              : progress
            : notice}
        </span>
        {runBusy && (
          <button
            ref={cancelButton}
            className="text-button"
            type="button"
            aria-disabled={!run || cancelling || run.cancel_requested}
            onClick={() => void cancelRun()}
          >
            Cancel
          </button>
        )}
      </div>
      {demoMode && (
        <div className="demo-banner">
          <Icon name="spark" size={16} />
          <span>
            DEMO · Saved source-backed examples, generated{" "}
            {new Date(demo.generated_at).toLocaleDateString("en-GB")}. Dates,
            hours and prices are not current advice.
          </span>
          <button
            className="text-button"
            onClick={() => {
              setDemoSnapshot(demoPlan());
              setDiff(null);
              setDayIndex(0);
              setSelected(null);
              setNotice("");
              setView("plan");
            }}
          >
            Reset example
          </button>
        </div>
      )}
      <div className="workspace-grid">
        <aside
          className={"chat-panel mobile-" + mobile}
          aria-label="Cultural discovery"
        >
          <div className="chat-heading">
            <h2>Search or plan</h2>
          </div>
          {!live && (
            <div
              className="search-scope"
              role="group"
              aria-label="Search scope"
            >
              <button
                aria-pressed={kind === "place"}
                onClick={() => {
                  setKind("place");
                  if (demoMode) setHits(demoHits("place"));
                }}
              >
                London places
              </button>
              <button
                aria-pressed={kind === "destination"}
                onClick={() => {
                  setKind("destination");
                  if (demoMode) setHits(demoHits("destination"));
                }}
              >
                Destinations
              </button>
            </div>
          )}
          <div className="chat-scroll">
            <div className="assistant-note">
              <span className="assistant-avatar">
                <Icon name="compass" size={18} />
              </span>
              <div>
                <strong>Your cultural field notes</strong>
                <p>
                  {demoMode
                    ? "Explore saved discoveries, view the two-day London example and play its recorded edit. Everything here works without the API."
                    : live
                      ? "Include your dates, interests and any limits on walking, budget or access."
                      : "Find places by interest, then use Plan these places to build a trip from the results."}
                </p>
                {!demoMode && chatLinked && trip && !proposal && (
                  <p>
                    Editing saved revision {trip.revision}. Try “Remove” or
                    “Replace” followed by the visit name.
                  </p>
                )}
              </div>
            </div>
            {history?.messages.map((message) => (
              <div className={"chat-message " + message.role} key={message.id}>
                <small>{message.role === "user" ? "YOU" : "FIELD NOTES"}</small>
                <p>{message.text}</p>
              </div>
            ))}
            {!history && !live && (
              <div className="interest-hints">
                {hints.map((hint) => (
                  <button
                    disabled={busy}
                    key={hint}
                    onClick={() => {
                      setQuery(hint);
                      void send(undefined, false, hint);
                    }}
                  >
                    {hint}
                    <Icon name="arrow" size={14} />
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="chat-bottom">
            {!demoMode && (history || trip || proposal) && (
              <button
                className="text-button"
                disabled={busy}
                onClick={startNewTrip}
                type="button"
              >
                New trip
              </button>
            )}
            {retryTurn && (
              <div className="retry-actions">
                <button
                  className="secondary small"
                  disabled={
                    busy ||
                    (pending.current?.body.mode === "live" &&
                      needsProof &&
                      !turnstileToken)
                  }
                  onClick={() => void send(undefined, true)}
                >
                  Retry the same request
                </button>
                <button
                  className="text-button"
                  disabled={busy}
                  onClick={() => {
                    pending.current = null;
                    setRetryTurn(false);
                    setLive(false);
                    setError("");
                    setNotice(
                      "Ready for a new local request. An earlier submission may already be saved; Reconnect checks your conversation.",
                    );
                  }}
                >
                  Start a different request
                </button>
              </div>
            )}
            {!demoMode && pendingReview && (
              <button
                className="secondary"
                onClick={() => setDrawer({ kind: "review", id: pendingReview })}
              >
                Review pending change
              </button>
            )}
            {!demoMode && live && needsProof && caps?.turnstile?.site_key && (
              <TurnstileCheck
                key={challenge}
                siteKey={caps.turnstile.site_key}
                onToken={setTurnstileToken}
              />
            )}
            {!demoMode && (
              <div
                className="request-mode"
                role="group"
                aria-label="Request type"
              >
                <button
                  type="button"
                  aria-pressed={!live}
                  disabled={busy || retryTurn}
                  onClick={() => {
                    setLive(false);
                    setTurnstileToken("");
                  }}
                >
                  Find places
                </button>
                <button
                  type="button"
                  aria-pressed={live}
                  disabled={busy || retryTurn || (!canLive && !live)}
                  onClick={() => setLive(true)}
                >
                  Plan with AI
                </button>
              </div>
            )}
            <form className="chat-input" onSubmit={(e) => void send(e)}>
              <label className="sr-only" htmlFor="interest">
                {live ? "Describe your trip" : "Your cultural interests"}
              </label>
              <textarea
                id="interest"
                rows={2}
                maxLength={240}
                placeholder={
                  demoMode
                    ? "Filter the saved discoveries…"
                    : live
                      ? "Two days in London with children, including Roman history…"
                      : "Museums, medieval stories, architecture…"
                }
                aria-describedby="request-help"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                disabled={busy}
              />
              <button
                className="send-button"
                disabled={
                  busy ||
                  !query.trim() ||
                  retryTurn ||
                  (live && !editing && needsProof && !turnstileToken)
                }
              >
                {requestLabel}
                <Icon name="arrow" size={16} />
              </button>
            </form>
            <p className="chat-capability" id="request-help">
              {demoMode
                ? "Search the saved examples."
                : live
                  ? `${caps?.llm_provider === "gemini" ? "Gemini 2.5 Flash" : caps?.llm_provider === "mistral" ? "Mistral Small" : "Live AI"} · ${quota ? Math.max(0, quota.live_turn_limit - quota.live_turns_used) : "…"} turns left`
                  : canLive
                    ? "Catalogue search uses no AI."
                    : "AI planning unavailable. Catalogue search and manual planning are available."}
            </p>
            {!demoMode && live && caps?.live_ai && (
              <label className="check-row live-toggle">
                <input
                  type="checkbox"
                  checked={liveEstimates}
                  onChange={(e) => setLiveEstimates(e.target.checked)}
                />
                <span>
                  Allow estimated travel times between stops (walking or public
                  transport)
                </span>
              </label>
            )}
          </div>
        </aside>
        <main
          id="workspace"
          ref={mainPanel}
          tabIndex={-1}
          className={"main-panel mobile-" + mobile}
        >
          <div className="announcements">
            {error && (
              <div role="alert" className="error-banner">
                <p>{error}</p>
                {conflict && (
                  <button
                    className="secondary small"
                    disabled={busy}
                    onClick={() => void reloadLatest()}
                  >
                    Load latest revision
                  </button>
                )}
                <button
                  className="text-button"
                  disabled={busy}
                  onClick={() => {
                    api.reset();
                    setReconnect((r) => r + 1);
                  }}
                >
                  Reconnect
                </button>
                {offline && (
                  <button
                    className="text-button"
                    onClick={() => switchMode(true)}
                  >
                    Open offline demo
                  </button>
                )}
                <button className="text-button" onClick={() => setError("")}>
                  Dismiss
                </button>
              </div>
            )}
          </div>
          {view === "explore" ? (
            <>
              <div className="page-title">
                <div>
                  <span className="eyebrow">
                    {kind === "place"
                      ? "THE LONDON EDIT"
                      : "PLACES WITH A STORY"}
                  </span>
                  <h1>Go a little deeper.</h1>
                  <p>Less ticking boxes. More finding your kind of place.</p>
                </div>
                <span className="editorial-mark" aria-hidden="true">
                  ✳
                </span>
              </div>
              <div className="results-heading">
                <div>
                  <h2>{activeQuery}</h2>
                  <span>
                    {hits.length} source-backed{" "}
                    {kind === "place" ? "places" : "destinations"}
                    {demoMode ? " · saved examples" : ""}
                  </span>
                </div>
                <button
                  className="primary small"
                  disabled={busy || (!demoMode && !canPlan)}
                  onClick={() =>
                    demoMode ? setView("plan") : setDrawer({ kind: "form" })
                  }
                >
                  {demoMode
                    ? "View saved itinerary"
                    : kind === "destination"
                      ? "Plan London"
                      : "Plan these places"}
                  <Icon name="arrow" size={16} />
                </button>
              </div>
              {booting && (
                <div className="loading-state" role="status">
                  <span className="spinner" />
                  Opening the cultural catalogue…
                </div>
              )}
              {!booting && hits.length === 0 && (
                <div className="empty-state">
                  <Icon name="search" size={30} />
                  <h3>No supported matches yet.</h3>
                  <p>
                    Try a different interest or explore the saved demo. No facts
                    will be filled in to force a match.
                  </p>
                </div>
              )}
              <div className="result-list">
                {hits.map((hit, index) => (
                  <article
                    className={
                      "place-card " + (selected === hit.id ? "is-selected" : "")
                    }
                    key={hit.id}
                    data-place-id={hit.id}
                  >
                    <div
                      className={"place-art art-" + (index % 4)}
                      aria-hidden="true"
                    >
                      <span className="art-circle" />
                      <Icon
                        name={
                          hit.category === "church"
                            ? "spark"
                            : hit.category === "park"
                              ? "compass"
                              : "book"
                        }
                        size={48}
                      />
                      <span className="art-index">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                    </div>
                    <div className="place-card-body">
                      <div className="card-topline">
                        <span className="eyebrow">
                          {(hit.category ?? "destination").replaceAll("_", " ")}
                        </span>
                        <span className="badge">
                          {hit.coverage === "discovery_only"
                            ? "Discovery only"
                            : hit.coverage === "planning_supported"
                              ? "London planning"
                              : "Cultural sources"}
                        </span>
                      </div>
                      <h3>
                        <button
                          className="place-title"
                          aria-pressed={selected === hit.id}
                          onClick={() => selectPlace(hit.id)}
                        >
                          {hit.name}
                        </button>
                      </h3>
                      <p className="excerpt">{hit.evidence[0]?.text}</p>
                      <div className="card-footer">
                        <span>
                          <Icon name="pin" size={14} />
                          {kind === "place"
                            ? "London"
                            : (hit.country_code ?? "Destination")}
                        </span>
                        <button
                          className="text-button"
                          onClick={() =>
                            setDrawer({ kind: "place", id: hit.id })
                          }
                        >
                          Read field notes
                          <Icon name="arrow" size={14} />
                        </button>
                      </div>
                      {kind === "destination" && (
                        <small>
                          {hit.coverage === "discovery_only"
                            ? "Explore the culture; itinerary planning is currently London-only."
                            : "Itinerary planning available with explicit uncertainty."}
                        </small>
                      )}
                    </div>
                  </article>
                ))}
              </div>
              <div className="editorial-footer">
                <span>CURIOUS BY NATURE.</span>
                <p>
                  Every discovery starts with a source.
                  <br />
                  Every good journey leaves room to wander.
                </p>
              </div>
            </>
          ) : (
            <>
              <div className="page-title plan-title">
                <div>
                  <span className="eyebrow">YOUR CULTURAL JOURNEY</span>
                  <h1>London, at your pace.</h1>
                  <p>
                    {demoMode
                      ? "A saved example, ready to explore."
                      : trip && !proposal
                        ? "Your saved field notes, one thoughtful day at a time."
                        : "A proposal to review, not a reservation."}
                  </p>
                </div>
                <Icon name="compass" size={42} />
              </div>
              {!snapshot ? (
                <div className="plan-empty">
                  <Icon name="calendar" size={44} />
                  <h2>
                    A little planning.
                    <br />A lot to discover.
                  </h2>
                  <p>
                    Choose your dates and interests. We’ll leave room for
                    travel, meals and the unknown.
                  </p>
                  <button
                    className="primary"
                    disabled={busy || !canPlan}
                    onClick={() => setDrawer({ kind: "form" })}
                  >
                    Create a London proposal
                    <Icon name="arrow" />
                  </button>
                </div>
              ) : (
                <>
                  <div className="plan-toolbar">
                    <span className={"status-pill " + snapshot.report.status}>
                      {statusLabel[snapshot.report.status]}
                    </span>
                    <span>
                      {demoMode
                        ? "Saved demo"
                        : proposal
                          ? "Unsaved proposal"
                          : "Revision " + trip?.revision}
                    </span>
                    <button
                      className="text-button"
                      onClick={() => setDrawer({ kind: "report" })}
                    >
                      Assumptions & checks
                      <Icon name="chevron" size={13} />
                    </button>
                  </div>
                  <RequestSummary constraints={snapshot.constraints} />
                  <div className="uncertainty-note">
                    <Icon name="clock" size={17} />
                    <p>{visitingChecks(snapshot)}</p>
                  </div>
                  {proposal && (
                    <div className="save-panel">
                      <label className="check-row">
                        <input
                          type="checkbox"
                          checked={accepted}
                          onChange={(e) => setAccepted(e.target.checked)}
                        />
                        <span>
                          I have reviewed and accept the unverified facts and
                          estimates.
                        </span>
                      </label>
                      <button
                        className="primary small"
                        disabled={
                          busy ||
                          (snapshot.report.status === "provisional" &&
                            !accepted) ||
                          ["infeasible", "needs_clarification"].includes(
                            snapshot.report.status,
                          )
                        }
                        onClick={() => void save()}
                      >
                        Save to this browser
                      </button>
                    </div>
                  )}
                  {demoMode && snapshot.report.status !== "infeasible" && (
                    <div className="demo-edit">
                      <p>
                        See a narrow edit: remove one visit and preserve the
                        second day exactly.
                      </p>
                      <button
                        className="secondary small"
                        onClick={() => {
                          const next = demoEdit();
                          setDiffBase(demoPlan());
                          setDemoSnapshot(next.snapshot);
                          setDiff(next.diff);
                          setDayIndex(0);
                          setSelected(null);
                          setNotice(
                            "Recorded edit played. No new planning or provider call occurred.",
                          );
                        }}
                      >
                        Play saved edit
                      </button>
                      <button
                        className="secondary small"
                        onClick={() => {
                          setDemoSnapshot(demoInfeasible());
                          setDayIndex(0);
                          setDiff(null);
                          setSelected(null);
                          setNotice(
                            "Two required places cannot both fit a walking-only trip with a zero-metre walking limit.",
                          );
                        }}
                      >
                        Show an infeasible request
                      </button>
                    </div>
                  )}
                  {diff && (
                    <div className="diff-banner" role="status">
                      <span>
                        {diff.added_item_ids.length} added ·{" "}
                        {diff.removed_item_ids.length} removed ·{" "}
                        {diff.changed_items.length} changed ·{" "}
                        {diff.preserved_item_ids.length} preserved
                      </span>
                      <button
                        className="text-button"
                        onClick={() => setDrawer({ kind: "diff" })}
                      >
                        Review changes
                      </button>
                    </div>
                  )}
                  {story && (
                    <section className="trip-story" aria-label="Why this plan">
                      {story.overview && (
                        <>
                          <h3>Why this plan</h3>
                          <p>{story.overview}</p>
                        </>
                      )}
                      {story.needs.length > 0 && (
                        <ul className="needs">
                          {story.needs.map((n) => (
                            <li key={n.need} className={"need-" + n.status}>
                              <strong>{n.need}</strong>{" "}
                              <span className="need-status">
                                {
                                  {
                                    applied: "applied",
                                    partly: "partly checked",
                                    not_applied: "not applied",
                                    not_verifiable: "cannot be checked",
                                  }[n.status]
                                }
                              </span>
                              <span> — {n.detail}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </section>
                  )}
                  <Timeline
                    snapshot={snapshot}
                    notes={story?.stops ?? {}}
                    food={food}
                    ideas={ideas[String(snapshot.days[dayIndex]?.date)] ?? []}
                    dayIndex={dayIndex}
                    setDay={(index) => {
                      setDayIndex(index);
                      setSelected(null);
                    }}
                    selected={selected}
                    onSelect={selectPlace}
                    onDetails={(id) => setDrawer({ kind: "place", id })}
                    onEdit={edit}
                    editable={!demoMode && !!trip && !proposal && !busy}
                  />
                  {!demoMode && (
                    <div className="plan-bottom">
                      <small>
                        Saved trips belong to this browser cookie. Losing it
                        loses access. Clearing local view does not delete server
                        records.
                      </small>
                      <div>
                        <button
                          className="text-button"
                          disabled={busy}
                          onClick={() => setDrawer({ kind: "form" })}
                        >
                          New proposal
                        </button>
                        {trip && (
                          <button
                            className="text-button"
                            disabled={busy}
                            onClick={() => void reloadLatest()}
                          >
                            Reload saved trip
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </main>
        <div className={"map-column mobile-" + mobile}>
          <Suspense
            fallback={<div className="loading-state">Opening map…</div>}
          >
            <TravelMap
              places={mapPlaces}
              selected={selected}
              onSelect={selectPlace}
              selectionVersion={selectionVersion}
              snapshot={view === "plan" ? snapshot : null}
              dayIndex={dayIndex}
              label={
                view === "plan" || kind === "place" ? "London" : "Destinations"
              }
            />
          </Suspense>
          {selected && (
            <div className="map-selected">
              <span>SELECTED PLACE</span>
              <strong>{mapPlaces.find((p) => p.id === selected)?.name}</strong>
              <button
                className="text-button"
                onClick={() => {
                  const item = snapshot?.days
                    .flatMap((d) => d.items)
                    .find((i) => i.id === selected);
                  setDrawer({ kind: "place", id: item?.place_id ?? selected });
                }}
              >
                Open field notes
                <Icon name="arrow" size={14} />
              </button>
            </div>
          )}
        </div>
      </div>
      <footer className="app-footer">
        <span>fieldtrip · Travel with context.</span>
        <span>Sources before certainty. No bookings or payments.</span>
        <nav className="legal-links" aria-label="Legal">
          <a href="/privacy.html">Privacy</a>
          <a href="/terms.html">Terms</a>
          <a href="/credits.html">Credits</a>
          {!demoMode && <DeleteData />}
        </nav>
      </footer>
      {drawer && (
        <Drawer
          title={
            drawer.kind === "form"
              ? "Plan these places yourself."
              : drawer.kind === "report"
                ? "Room for the unknown."
                : drawer.kind === "diff"
                  ? "A considered change."
                  : drawer.kind === "review"
                    ? "Review the exact change."
                    : drawer.kind === "edit"
                      ? "Change one thing."
                      : (place?.name ?? "Opening field notes…")
          }
          onClose={() => setDrawer(null)}
        >
          {drawer.kind === "review" && (
            <MutationReviewPanel
              key={drawer.id}
              id={drawer.id}
              onDismiss={() => {
                remember("review");
                setPendingReview(undefined);
                setDrawer(null);
              }}
              onResolved={(review) => {
                if (review.result) {
                  setDiffBase(review.before);
                  setTrip(review.result);
                  setProposal(null);
                  setDiff(review.result.diff ?? null);
                  setView("plan");
                  remember("trip", review.result.id);
                  setNotice(
                    "Reviewed change saved as revision " +
                      review.result.revision +
                      ".",
                  );
                } else
                  setNotice(
                    "Review dismissed. Your saved itinerary is unchanged.",
                  );
                remember("review");
                setPendingReview(undefined);
                setDrawer(null);
              }}
            />
          )}
          {drawer.kind === "form" && (
            <>
              <PlanForm
                city={city}
                query={activeQuery}
                busy={opBusy}
                onSubmit={(body) => void build(body)}
              />
              {error && (
                <p role="alert" className="form-error">
                  {error}
                </p>
              )}
            </>
          )}
          {drawer.kind === "place" && (
            <>
              {detailError ? (
                <p role="alert">{detailError}</p>
              ) : place ? (
                <>
                  <PlaceNotes place={place} />
                  {demoMode &&
                    (snapshot?.candidates.find((c) => c.id === place.id)
                      ?.sources?.length ?? 0) > 0 && (
                      <Sources
                        sources={
                          snapshot!.candidates.find((c) => c.id === place.id)!
                            .sources!
                        }
                      />
                    )}
                </>
              ) : (
                <p role="status">Loading source-backed details…</p>
              )}
            </>
          )}
          {drawer.kind === "report" && snapshot && (
            <div className="report">
              <span className={"status-pill " + snapshot.report.status}>
                {statusLabel[snapshot.report.status]}
              </span>
              <h3>Assumptions</h3>
              <ul>
                {snapshot.report.assumptions?.map((text, index) => (
                  <li key={index}>{text}</li>
                ))}
              </ul>
              <h3>Facts to verify ({snapshot.report.unknowns?.length ?? 0})</h3>
              <ul>
                {snapshot.report.unknowns?.map((issue, index) => (
                  <li key={index}>
                    <strong>
                      {issue.code.replaceAll("_", " ").toLowerCase()}
                    </strong>
                    <p>{issue.details}</p>
                  </li>
                ))}
              </ul>
              {(snapshot.report.hard_violations?.length ?? 0) > 0 && (
                <>
                  <h3>Conflicts</h3>
                  <ul>
                    {snapshot.report.hard_violations?.map((issue, index) => (
                      <li key={index}>{issue.details}</li>
                    ))}
                  </ul>
                </>
              )}
              <h3>Scope notes</h3>
              <ul>
                {snapshot.report.warnings?.map((text, index) => (
                  <li key={index}>{text}</li>
                ))}
              </ul>
            </div>
          )}
          {drawer.kind === "diff" && diff && snapshot && (
            <>
              <DiffView diff={diff} before={diffBase} after={snapshot} />
              {error && (
                <p role="alert" className="form-error">
                  {error}
                </p>
              )}
            </>
          )}
          {drawer.kind === "edit" && snapshot && (
            <>
              <EditForm
                edit={drawer.edit}
                snapshot={snapshot}
                busy={opBusy}
                onApply={(value) => void applyEdit(value)}
                onReview={
                  demoMode ? undefined : (value) => void previewEdit(value)
                }
              />
              {error && (
                <p role="alert" className="form-error">
                  {error}
                </p>
              )}
            </>
          )}
          <div className="drawer-footer">
            <Link href="https://www.wikidata.org/wiki/Wikidata:Licensing">
              About source licences
            </Link>
            <small>
              Knowledge coverage and visiting verification are different.
            </small>
          </div>
        </Drawer>
      )}
    </>
  );
}
