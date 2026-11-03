import type { components } from "./generated/api";
type Schemas = components["schemas"];
export type Hit = Schemas["SearchHit"];
export type SearchResponse = Schemas["SearchResponse"];
export type SearchReceipt = Schemas["SearchReceipt"];
// The backend serializes default_factory output fields. OpenAPI also describes their
// optional request shape; strengthen these fields for response-only view models.
export type Item = Schemas["Item"] & { id: string };
export type Day = Omit<Schemas["Day"], "items" | "legs"> & {
  id: string;
  items: Item[];
  legs: Schemas["Leg"][];
};
export type Snapshot = Omit<Schemas["Snapshot"], "days"> & { days: Day[] };
export type Trip = Omit<Schemas["ItineraryView"], "snapshot"> & {
  snapshot: Snapshot;
};
export type Proposal = Omit<Schemas["ProposalView"], "snapshot"> & {
  snapshot: Snapshot;
};
export type Edit = Schemas["EditRequest"];
export type Generate = Schemas["GenerateRequest"];
export type Run = Schemas["RunView"];
export type Submission = Schemas["Submission"];
export type Turn = Schemas["TurnInput"];
export type History = Schemas["ConversationHistory"];
export type Citation = Schemas["Citation"];
export type Diff = Schemas["TripDiff"];
export interface Capabilities {
  phase: number;
  live_ai: boolean;
  llm_provider?: "mistral" | "gemini";
  llm_model?: string;
  turnstile?: {
    required_for_live: boolean;
    site_key: string | null;
    action: string;
  };
  agent_runs: boolean;
  planning: boolean;
  tools: Record<string, string>;
  search_mode: string;
}
export interface Quota {
  live_turns_used: number;
  live_turn_limit: number;
  live_enabled: boolean;
}
export type Place = Schemas["PlaceDetails"];
export type DetailsResponse = Schemas["DetailsEnvelope"];
export type Review = Omit<
  Schemas["ReviewView"],
  "snapshot" | "before" | "result"
> & {
  snapshot: Snapshot;
  before: Snapshot | null;
  result: Trip | null;
};
export type ReviewDecision = Schemas["ReviewDecision"];
export type ReviewRequest = Schemas["ReviewRequest"];
export interface MapPlace {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  index?: number;
}
