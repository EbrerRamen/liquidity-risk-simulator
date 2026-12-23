/** FX rates API (TECHNICAL_PLAN §4.3): rate_to_base = base units per 1 unit of currency. */
import { call, callVoid, http, type Schemas } from "./client";

/** `trend`: the last 30 business-day rates, oldest first, for a sparkline. Changes are fractions. */
export type FxLatest = Schemas["FxLatest"];
export type FxHistoryPoint = Schemas["FxHistoryPoint"];
/** `replace`: overwrite an existing rate for the same currency and date. */
export type FxRateInput = Schemas["FxRateInput"];

export const fxRatesApi = {
  latest: (asOf?: string): Promise<FxLatest[]> => call(http.GET("/api/v1/fx-rates/latest", { params: { query: { as_of: asOf } } })),
  history: (ccy: string, from?: string, to?: string): Promise<FxHistoryPoint[]> =>
    call(http.GET("/api/v1/fx-rates", { params: { query: { currency_code: ccy, from, to } } })),
  create: (input: FxRateInput): Promise<FxHistoryPoint> => call(http.POST("/api/v1/fx-rates", { body: input })),
  remove: (id: number): Promise<void> => callVoid(http.DELETE("/api/v1/fx-rates/{id}", { params: { path: { id } } })),
};
