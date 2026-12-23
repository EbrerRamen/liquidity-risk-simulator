/** Cash flows API (TECHNICAL_PLAN §4.3, §5.4). Types are generated from the backend's OpenAPI document. */
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type CashFlowFilters = QueryOf<"/api/v1/cash-flows">;
export type CashFlowView = NonNullable<CashFlowFilters["view"]>;
/** `overdue`: projected but past its expected date (derived, never stored, §5.4). */
export type CashFlowItem = Schemas["CashFlowItem"];
/** Adds the note, base amount and `actions`: what the caller's role could do to this flow, given its state. */
export type CashFlow = Schemas["CashFlow"];
export type CashFlowInput = Schemas["CashFlowInput"];
export type CashFlowPatch = Schemas["CashFlowPatch"];
export type SettleInput = Schemas["SettleInput"];
export type FailInput = Schemas["FailInput"];
export type CashFlowSummary = Schemas["CashFlowSummary"];

const one = (id: string) => ({ params: { path: { id } } });

export const cashFlowsApi = {
  list: (f: CashFlowFilters): Promise<Page<CashFlowItem>> => call(http.GET("/api/v1/cash-flows", { params: { query: f } })),
  get: (id: string): Promise<CashFlow> => call(http.GET("/api/v1/cash-flows/{id}", one(id))),
  summary: (f: CashFlowFilters): Promise<CashFlowSummary> => call(http.GET("/api/v1/cash-flows/summary", { params: { query: f } })),
  create: (input: CashFlowInput): Promise<CashFlow> => call(http.POST("/api/v1/cash-flows", { body: input })),
  update: (id: string, patch: CashFlowPatch): Promise<CashFlow> => call(http.PATCH("/api/v1/cash-flows/{id}", { ...one(id), body: patch })),
  settle: (id: string, input: SettleInput): Promise<CashFlow> => call(http.POST("/api/v1/cash-flows/{id}/settle", { ...one(id), body: input })),
  fail: (id: string, input: FailInput): Promise<CashFlow> => call(http.POST("/api/v1/cash-flows/{id}/fail", { ...one(id), body: input })),
  cancel: (id: string, version: number): Promise<CashFlow> =>
    call(http.POST("/api/v1/cash-flows/{id}/cancel", { ...one(id), body: { version } })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/cash-flows/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: CashFlowFilters) => exportCsv("/api/v1/cash-flows/export.csv", f),
};
