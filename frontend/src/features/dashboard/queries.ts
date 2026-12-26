/**
 * Dashboard queries. Each wraps one /dashboard/* endpoint.
 * keepPreviousData holds the last render while new filters load, so charts dim
 * instead of flashing skeletons.
 */
import { keepPreviousData, useQuery, type UseQueryResult } from "@tanstack/react-query";
import { isApiError } from "@/api/problem";
import { dashboardApi as api, type DashboardFilters } from "@/api/dashboard";

const opts = { placeholderData: keepPreviousData } as const;

export const useKpis = (f: DashboardFilters) => useQuery({ queryKey: ["dashboard", "kpis", f], queryFn: () => api.kpis(f), ...opts });
export const useProjection = (f: DashboardFilters) =>
  useQuery({ queryKey: ["dashboard", "projection", f.horizon, f.currency], queryFn: () => api.projection(f), ...opts });
export const useCashHistory = (f: DashboardFilters) =>
  useQuery({ queryKey: ["dashboard", "cash-history", f.lookback, f.currency], queryFn: () => api.cashHistory(f), ...opts });
export const useFlows = (f: DashboardFilters) => useQuery({ queryKey: ["dashboard", "flows", f], queryFn: () => api.flows(f), ...opts });
export const useMaturitySchedule = (f: DashboardFilters) =>
  useQuery({ queryKey: ["dashboard", "maturity-schedule", f.horizon, f.currency], queryFn: () => api.maturitySchedule(f), ...opts });
export const useCurrencyDistribution = () =>
  useQuery({ queryKey: ["dashboard", "currency-distribution"], queryFn: api.currencyDistribution, ...opts });
export const useConcentration = (basis: "funding" | "credit") =>
  useQuery({ queryKey: ["dashboard", "concentration", basis], queryFn: () => api.concentration(basis), ...opts });
export const useRiskDistribution = () => useQuery({ queryKey: ["dashboard", "risk-distribution"], queryFn: api.riskDistribution, ...opts });
export const useUpcomingMaturities = (f: DashboardFilters) =>
  useQuery({ queryKey: ["dashboard", "upcoming", f.horizon, f.currency], queryFn: () => api.upcomingMaturities(f), ...opts });
export const useFindings = (f: DashboardFilters) =>
  useQuery({ queryKey: ["dashboard", "findings", f.horizon, f.currency], queryFn: () => api.findings(f), ...opts });

/** Props for <ChartCard> from a query: status, dimmed refresh, error and retry. */
export function cardState(q: UseQueryResult<unknown>) {
  return {
    status: q.status,
    refreshing: q.isPlaceholderData,
    error: q.error ? { message: q.error.message, requestId: isApiError(q.error) ? q.error.requestId : undefined } : undefined,
    onRetry: () => void q.refetch(),
  };
}
