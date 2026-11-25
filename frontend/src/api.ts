import type {
  Review,
  ReviewDecision,
  ReviewRequest,
  Capabilities,
  Edit,
  Generate,
  History,
  DetailsResponse,
  Proposal,
  Quota,
  Run,
  SearchResponse,
  Submission,
  Trip,
  Turn,
} from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public requestId?: string,
  ) {
    super(code);
  }
}
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code.startsWith("TURNSTILE_"))
      return "Complete a fresh security check and retry the same request. Local discovery and the saved demo remain available.";
    if (error.code === "REPEATED_ACTION")
      return "The request stopped after a repeated action. Completed results are kept.";
    if (error.code === "REVIEW_EXPIRED")
      return "This review expired. Prepare a fresh change before applying it.";
    if (
      [
        "REVIEW_STALE",
        "REVIEW_HASH_MISMATCH",
        "REVIEW_DECISION_CONFLICT",
      ].includes(error.code)
    )
      return "This review no longer matches the saved change. Reload the trip and prepare a fresh review.";
    if (error.code === "REVIEW_CANCELLED")
      return "This request was cancelled or interrupted. Prepare a fresh review.";
  }
  if (!(error instanceof ApiError))
    return "The local service could not be reached. Your current plan is preserved. Reconnect or try the saved demo.";
  if (error.status === 401 || error.status === 403)
    return "Your session is unavailable or needs reconnecting. No change was applied. Keep this browser cookie to retain access.";
  if (error.code === "REVISION_CONFLICT")
    return "This itinerary changed in another tab. Your displayed version is preserved. Load the latest version before editing again.";
  if (error.code === "IDEMPOTENCY_CONFLICT")
    return "That request key belongs to a different change. Reload the saved trip before starting a new edit.";
  if (error.status === 429)
    return "The request or usage limit has been reached. Wait before retrying, or explore the saved demo.";
  if (error.code === "PROVISIONAL_ACCEPTANCE_REQUIRED")
    return "Review and accept the unverified facts before saving or editing this provisional plan.";
  if (error.code === "VISIT_LOCKED")
    return "This visit is locked or has a fixed appointment. Choose another visit.";
  if (error.code === "PROPOSAL_EXPIRED")
    return "This proposal expired. Build a new proposal before saving.";
  if (error.status === 409)
    return "That change cannot fit the current constraints. The saved plan is unchanged. Try another place or keep the current visit.";
  if (error.status === 404)
    return "This resource is not available to this browser session. Your existing view has been kept.";
  if (error.status === 422)
    return "Check the dates, daily hours, walking limits and other preferences, then try again.";
  return "This capability is currently unavailable. Local discovery and the saved demo remain available.";
}

export class Api {
  private csrf = "";
  private identity: Promise<void> | null = null;
  reset() {
    this.csrf = "";
    this.identity = null;
  }
  async request<T>(
    path: string,
    body?: unknown,
    key?: string,
    method?: string,
    turnstileToken?: string,
  ): Promise<T> {
    if (
      !path.startsWith("/api/v1/") ||
      path.includes("..") ||
      path.includes("://")
    )
      throw new Error("Invalid API path");
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(path, {
        method: method ?? (body === undefined ? "GET" : "POST"),
        credentials: "same-origin",
        headers: {
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
          ...(this.csrf ? { "X-CSRF-Token": this.csrf } : {}),
          ...(key ? { "Idempotency-Key": key } : {}),
          ...(turnstileToken ? { "X-Turnstile-Token": turnstileToken } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new ApiError(
          response.status,
          String(error.code ?? "UNAVAILABLE"),
          error.request_id,
        );
      }
      if (response.status === 204) return undefined as T;
      return (await response.json()) as T;
    } finally {
      window.clearTimeout(timeout);
    }
  }
  session() {
    if (!this.identity)
      this.identity = this.request<{ csrf_token: string }>(
        "/api/v1/sessions",
        {},
      )
        .then((identity) => {
          this.csrf = identity.csrf_token;
        })
        .catch((error) => {
          this.identity = null;
          throw error;
        });
    return this.identity;
  }
  async forget() {
    await this.session();
    await this.request<void>("/api/v1/session", undefined, undefined, "DELETE");
    this.reset();
  }
  capabilities = () => this.request<Capabilities>("/api/v1/capabilities");
  quota = () => this.request<Quota>("/api/v1/quota");
  destinations = (query: string) =>
    this.request<SearchResponse>("/api/v1/search/destinations", {
      query,
      limit: 6,
    });
  places = (query: string, destinationId: string, excludeIds: string[] = []) =>
    this.request<SearchResponse>("/api/v1/search/places", {
      query,
      destination_id: destinationId,
      exclude_ids: excludeIds,
      limit: 8,
    });
  async details(id: string) {
    const response = await this.request<DetailsResponse>(
      "/api/v1/places/" + id,
    );
    const place = response.data?.places[0];
    if (!place) throw new ApiError(502, "INVALID_TOOL_RESULT");
    return place;
  }
  history = (id: string) =>
    this.request<History>("/api/v1/conversations/" + id);
  conversation = () =>
    this.request<{ id: string }>("/api/v1/conversations", {
      title: "Cultural field notes",
    });
  submit = (conversationId: string, body: Turn, key: string, token?: string) =>
    this.request<Submission>(
      `/api/v1/conversations/${conversationId}/messages`,
      body,
      key,
      undefined,
      body.mode === "live" ? token : undefined,
    );
  run = (id: string) => this.request<Run>("/api/v1/runs/" + id);
  cancel = (id: string) => this.request<Run>(`/api/v1/runs/${id}/cancel`, {});
  proposal = (id: string) =>
    this.request<Proposal>("/api/v1/itinerary-proposals/" + id);
  propose = (body: Generate) =>
    this.request<Proposal>("/api/v1/itinerary-proposals", body);
  save = (proposalId: string, accept: boolean, key: string) =>
    this.request<Trip>("/api/v1/itineraries", {
      proposal_id: proposalId,
      accept_provisional: accept,
      idempotency_key: key,
    });
  trip = (id: string, revision?: number) =>
    this.request<Trip>(
      `/api/v1/itineraries/${id}${revision ? "?revision=" + revision : ""}`,
    );
  edit = (id: string, edit: Edit, key: string) =>
    this.request<Trip>(`/api/v1/itineraries/${id}/edits`, edit, key);
  prepareReview = (body: ReviewRequest) =>
    this.request<Review>("/api/v1/mutation-reviews", body);
  review = (id: string) =>
    this.request<Review>(`/api/v1/mutation-reviews/${id}`);
  decideReview = (id: string, body: ReviewDecision) =>
    this.request<Review>(`/api/v1/mutation-reviews/${id}/decision`, body);
}
export const api = new Api();
export const uuid = () => crypto.randomUUID();
