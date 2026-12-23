/** Currency exposures API (TECHNICAL_PLAN §4.3, A2). Types are generated from the backend's OpenAPI document. */
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type ExposureFilters = QueryOf<"/api/v1/currency-exposures">;
/**
 * `rate` is S_c(T0), computed at read time; `base_equivalent` is signed (long
 * positive, short negative). Both are null when the currency has no rate yet.
 */
export type ExposureItem = Schemas["ExposureItem"];
export type Exposure = Schemas["CurrencyExposure"];
export type ExposureInput = Schemas["ExposureInput"];
export type ExposurePatch = Schemas["ExposurePatch"];
export type ExposureSummary = Schemas["ExposureSummary"];

const one = (id: string) => ({ params: { path: { id } } });

export const exposuresApi = {
  list: (f: ExposureFilters): Promise<Page<ExposureItem>> => call(http.GET("/api/v1/currency-exposures", { params: { query: f } })),
  get: (id: string): Promise<Exposure> => call(http.GET("/api/v1/currency-exposures/{id}", one(id))),
  summary: (f: ExposureFilters): Promise<ExposureSummary> => call(http.GET("/api/v1/currency-exposures/summary", { params: { query: f } })),
  create: (input: ExposureInput): Promise<Exposure> => call(http.POST("/api/v1/currency-exposures", { body: input })),
  update: (id: string, patch: ExposurePatch): Promise<Exposure> =>
    call(http.PATCH("/api/v1/currency-exposures/{id}", { ...one(id), body: patch })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/currency-exposures/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: ExposureFilters) => exportCsv("/api/v1/currency-exposures/export.csv", f),
};
