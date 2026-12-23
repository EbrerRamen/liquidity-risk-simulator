/** Money-market deals API (TECHNICAL_PLAN §4.3, §5.3). Types are generated from the backend's OpenAPI document. */
import type { CashFlowItem } from "./cashFlows";
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

/** `scope`: live = pending or settled (default); closed = matured, cancelled or failed. */
export type DealFilters = QueryOf<"/api/v1/deals">;
export type DealItem = Schemas["DealItem"];
/** Adds tenor, net interest (positive = received), the base-currency principal and flow counts. */
export type Deal = Schemas["Deal"];
export type DealInput = Schemas["DealInput"];
export type DealPatch = Schemas["DealPatch"];
export type ScheduleFlow = Schemas["ScheduleFlow"];
/** POST /deals/preview-schedule: the schedule for a draft deal, nothing saved. */
export type SchedulePreview = Schemas["SchedulePreview"];
export type DealSummary = Schemas["DealSummary"];

const one = (id: string) => ({ params: { path: { id } } });

export const dealsApi = {
  list: (f: DealFilters): Promise<Page<DealItem>> => call(http.GET("/api/v1/deals", { params: { query: f } })),
  get: (id: string): Promise<Deal> => call(http.GET("/api/v1/deals/{id}", one(id))),
  summary: (f: DealFilters): Promise<DealSummary> => call(http.GET("/api/v1/deals/summary", { params: { query: f } })),
  cashFlows: (id: string): Promise<CashFlowItem[]> => call(http.GET("/api/v1/deals/{id}/cash-flows", one(id))),
  previewSchedule: (input: DealInput): Promise<SchedulePreview> => call(http.POST("/api/v1/deals/preview-schedule", { body: input })),
  create: (input: DealInput): Promise<Deal> => call(http.POST("/api/v1/deals", { body: input })),
  update: (id: string, patch: DealPatch): Promise<Deal> => call(http.PATCH("/api/v1/deals/{id}", { ...one(id), body: patch })),
  cancel: (id: string, version: number): Promise<Deal> => call(http.POST("/api/v1/deals/{id}/cancel", { ...one(id), body: { version } })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/deals/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: DealFilters) => exportCsv("/api/v1/deals/export.csv", f),
};
