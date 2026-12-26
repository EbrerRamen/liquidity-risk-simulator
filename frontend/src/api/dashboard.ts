/**
 * Dashboard API (TECHNICAL_PLAN §4.3, M3.4): SQL aggregates with the §5 formulas.
 * T0 is the business date. `currency` is ALL (consolidated, in the base
 * currency) or one currency's own position in its own units. Money and ratios
 * arrive as decimal strings.
 */
import type { CurrencyCode } from "@/lib/reference";
import { call, http, type Schemas } from "./client";

export type Horizon = 7 | 14 | 30 | 90;
export type Lookback = 30 | 90 | 180;
export type CurrencyFilter = "ALL" | CurrencyCode;

export interface DashboardFilters {
  horizon: Horizon;
  lookback: Lookback;
  currency: CurrencyFilter;
}

export type KpiResponse = Schemas["Kpis"];
export type ProjectionResponse = Schemas["Projection"];
export type ProjectionPoint = Schemas["ProjectionPoint"];
export type CashHistoryResponse = Schemas["CashHistory"];
export type FlowsResponse = Schemas["Flows"];
export type FlowBucket = Schemas["FlowBucket"];
export type MaturityScheduleResponse = Schemas["MaturitySchedule"];
export type MaturityBucket = Schemas["MaturityBucket"];
export type CurrencyDistributionResponse = Schemas["CurrencyDistribution"];
export type ConcentrationResponse = Schemas["Concentration"];
export type RiskDistributionResponse = Schemas["RiskDistribution"];
export type UpcomingMaturities = Schemas["UpcomingMaturities"];
export type UpcomingMaturity = Schemas["UpcomingMaturity"];
export type Finding = Schemas["Finding"];

const scoped = (f: DashboardFilters) => ({ horizon_days: f.horizon, currency: f.currency });

export const dashboardApi = {
  kpis: (f: DashboardFilters) => call(http.GET("/api/v1/dashboard/kpis", { params: { query: scoped(f) } })),
  projection: (f: DashboardFilters) => call(http.GET("/api/v1/dashboard/cash-flow-projection", { params: { query: scoped(f) } })),
  cashHistory: (f: DashboardFilters) =>
    call(http.GET("/api/v1/dashboard/liquidity-history", { params: { query: { lookback_days: f.lookback, currency: f.currency } } })),
  flows: (f: DashboardFilters) =>
    call(http.GET("/api/v1/dashboard/inflows-outflows", { params: { query: { ...scoped(f), lookback_days: f.lookback } } })),
  maturitySchedule: (f: DashboardFilters) => call(http.GET("/api/v1/dashboard/maturity-schedule", { params: { query: scoped(f) } })),
  currencyDistribution: () => call(http.GET("/api/v1/dashboard/currency-distribution")),
  concentration: (basis: "funding" | "credit", top = 10) =>
    call(http.GET("/api/v1/dashboard/counterparty-concentration", { params: { query: { basis, top } } })),
  riskDistribution: () => call(http.GET("/api/v1/dashboard/risk-distribution")),
  upcomingMaturities: (f: DashboardFilters, limit = 8) =>
    call(http.GET("/api/v1/dashboard/upcoming-maturities", { params: { query: { ...scoped(f), limit } } })),
  findings: (f: DashboardFilters) => call(http.GET("/api/v1/dashboard/findings", { params: { query: scoped(f) } })),
};
