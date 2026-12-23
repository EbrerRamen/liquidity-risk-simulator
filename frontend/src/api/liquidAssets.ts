/** Liquid assets (securities buffer) API (TECHNICAL_PLAN §4.3). Types are generated from the backend's OpenAPI document. */
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type LiquidAssetFilters = QueryOf<"/api/v1/liquid-assets">;
/** `liquidity_value`: MV x (1 - haircut); zero when encumbered (§5.5). */
export type LiquidAssetItem = Schemas["LiquidAssetItem"];
export type LiquidAsset = Schemas["LiquidAsset"];
export type LiquidAssetInput = Schemas["LiquidAssetInput"];
export type LiquidAssetPatch = Schemas["LiquidAssetPatch"];
export type LiquidAssetSummary = Schemas["LiquidAssetSummary"];

const one = (id: string) => ({ params: { path: { id } } });

export const liquidAssetsApi = {
  list: (f: LiquidAssetFilters): Promise<Page<LiquidAssetItem>> => call(http.GET("/api/v1/liquid-assets", { params: { query: f } })),
  get: (id: string): Promise<LiquidAsset> => call(http.GET("/api/v1/liquid-assets/{id}", one(id))),
  summary: (f: LiquidAssetFilters): Promise<LiquidAssetSummary> => call(http.GET("/api/v1/liquid-assets/summary", { params: { query: f } })),
  create: (input: LiquidAssetInput): Promise<LiquidAsset> => call(http.POST("/api/v1/liquid-assets", { body: input })),
  update: (id: string, patch: LiquidAssetPatch): Promise<LiquidAsset> =>
    call(http.PATCH("/api/v1/liquid-assets/{id}", { ...one(id), body: patch })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/liquid-assets/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: LiquidAssetFilters) => exportCsv("/api/v1/liquid-assets/export.csv", f),
};
