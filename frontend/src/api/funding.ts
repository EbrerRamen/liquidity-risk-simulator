/** Funding sources API (TECHNICAL_PLAN §4.3). Types are generated from the backend's OpenAPI document. */
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type FundingFilters = QueryOf<"/api/v1/funding-sources">;
/**
 * `headroom`: limit minus drawn for lines and facilities; null for deposit pools.
 * `liquidity_treatment` (§5.5): deposits are funding; committed headroom counts only
 * if facilities are included; the rest are memo items.
 */
export type FundingListItem = Schemas["FundingItem"];
export type FundingSource = Schemas["FundingSource"];
export type FundingInput = Schemas["FundingInput"];
export type FundingPatch = Schemas["FundingPatch"];
export type FundingSummary = Schemas["FundingSummary"];

const one = (id: string) => ({ params: { path: { id } } });

export const fundingApi = {
  list: (f: FundingFilters): Promise<Page<FundingListItem>> => call(http.GET("/api/v1/funding-sources", { params: { query: f } })),
  get: (id: string): Promise<FundingSource> => call(http.GET("/api/v1/funding-sources/{id}", one(id))),
  summary: (f: FundingFilters): Promise<FundingSummary> => call(http.GET("/api/v1/funding-sources/summary", { params: { query: f } })),
  create: (input: FundingInput): Promise<FundingSource> => call(http.POST("/api/v1/funding-sources", { body: input })),
  update: (id: string, patch: FundingPatch): Promise<FundingSource> =>
    call(http.PATCH("/api/v1/funding-sources/{id}", { ...one(id), body: patch })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/funding-sources/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: FundingFilters) => exportCsv("/api/v1/funding-sources/export.csv", f),
};
