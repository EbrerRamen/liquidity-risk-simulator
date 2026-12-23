/** Counterparties API (TECHNICAL_PLAN §4.3). Types are generated from the backend's OpenAPI document. */
import type { Band, CounterpartyType, Rating } from "@/lib/reference";
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type { Band, CounterpartyType, Rating };

export type CounterpartyFilters = QueryOf<"/api/v1/counterparties">;
export type Assessment = Schemas["Assessment"];
export type CounterpartyListItem = Schemas["CounterpartyItem"];
export type Counterparty = Schemas["Counterparty"];
export type CounterpartySummary = Schemas["CounterpartySummary"];
export type RatingHistoryItem = Schemas["RatingHistoryItem"];
export type CounterpartyInput = Schemas["CounterpartyInput"];
/** PATCH body: changed fields plus the version the client last saw (optimistic locking). */
export type CounterpartyPatch = Schemas["CounterpartyPatch"];

const one = (id: string) => ({ params: { path: { id } } });

export const counterpartiesApi = {
  list: (f: CounterpartyFilters): Promise<Page<CounterpartyListItem>> => call(http.GET("/api/v1/counterparties", { params: { query: f } })),
  get: (id: string): Promise<Counterparty> => call(http.GET("/api/v1/counterparties/{id}", one(id))),
  summary: (id: string): Promise<CounterpartySummary> => call(http.GET("/api/v1/counterparties/{id}/summary", one(id))),
  ratingHistory: (id: string): Promise<RatingHistoryItem[]> => call(http.GET("/api/v1/counterparties/{id}/rating-history", one(id))),
  create: (input: CounterpartyInput): Promise<Counterparty> => call(http.POST("/api/v1/counterparties", { body: input })),
  update: (id: string, patch: CounterpartyPatch): Promise<Counterparty> =>
    call(http.PATCH("/api/v1/counterparties/{id}", { ...one(id), body: patch })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/counterparties/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: CounterpartyFilters) => exportCsv("/api/v1/counterparties/export.csv", f),
};
