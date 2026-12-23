/** Cash accounts API (TECHNICAL_PLAN §4.3): the opening-balance anchor of Cash(T0) per currency. */
import { call, callVoid, exportCsv, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type CashAccountFilters = QueryOf<"/api/v1/cash-accounts">;
/** `current_balance` is Cash(T0): opening balance plus settled flows after the opening date (§5.5). */
export type CashAccountItem = Schemas["CashAccountItem"];
export type CashAccount = Schemas["CashAccount"];
export type CashAccountInput = Schemas["CashAccountInput"];
export type CashAccountPatch = Schemas["CashAccountPatch"];

const one = (id: string) => ({ params: { path: { id } } });

export const cashAccountsApi = {
  list: (f: CashAccountFilters): Promise<Page<CashAccountItem>> => call(http.GET("/api/v1/cash-accounts", { params: { query: f } })),
  get: (id: string): Promise<CashAccount> => call(http.GET("/api/v1/cash-accounts/{id}", one(id))),
  create: (input: CashAccountInput): Promise<CashAccount> => call(http.POST("/api/v1/cash-accounts", { body: input })),
  update: (id: string, patch: CashAccountPatch): Promise<CashAccount> =>
    call(http.PATCH("/api/v1/cash-accounts/{id}", { ...one(id), body: patch })),
  remove: (id: string, version: number): Promise<void> =>
    callVoid(http.DELETE("/api/v1/cash-accounts/{id}", { params: { path: { id }, query: { version } } })),
  exportCsv: (f: CashAccountFilters) => exportCsv("/api/v1/cash-accounts/export.csv", f),
};
