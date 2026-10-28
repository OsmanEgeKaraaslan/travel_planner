import type { components } from "./generated/api";
type Schemas = components["schemas"];
export type Hit = Schemas["SearchHit"];
export type SearchResponse = Schemas["SearchResponse"];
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
export interface Place {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  category: string;
  sections: { text: string; citations: Citation[] }[];
  official_links: { value: string; evidence: string; citations: unknown[] }[];
  visiting_facts: { evidence: string };
  coverage: string;
}
export interface MapPlace {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  index?: number;
}
