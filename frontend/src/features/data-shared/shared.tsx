import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownLeft, ArrowUpRight, Lock } from "lucide-react";
import { counterpartiesApi } from "@/api/counterparties";
import { MAX_PAGE_SIZE, type Page } from "@/api/types";
import { useSession } from "@/app/session";
import type { DateRangePreset, FilterOption } from "@/components/data";
import { Badge, Tooltip, type Tone } from "@/components/ui";
import { addDays } from "@/lib/dates";
import { COUNTERPARTY_TYPE_LABEL, COUNTERPARTY_TYPES, DEAL_STATUS_LABEL, type DealStatus } from "@/lib/reference";

/* ---------- counterparty choices (filters and pickers) ---------- */

/** Every row of a paged list, for pickers that need the whole set (pages hold at most MAX_PAGE_SIZE). */
export async function listAll<T>(fetchPage: (page: number) => Promise<Page<T>>): Promise<T[]> {
  const first = await fetchPage(1);
  const pages = Math.ceil(first.total / first.page_size);
  const rest = await Promise.all(Array.from({ length: Math.max(0, pages - 1) }, (_, i) => fetchPage(i + 2)));
  return [first, ...rest].flatMap((p) => p.items);
}

export function useCounterpartyOptions() {
  const q = useQuery({
    queryKey: ["counterparties", "options"],
    queryFn: () => listAll((page) => counterpartiesApi.list({ status: "all", page, page_size: MAX_PAGE_SIZE, sort: "name" })),
    staleTime: 5 * 60_000,
  });
  const all = q.data ?? [];
  const filterOptions: FilterOption[] = all.map((c) => ({ value: c.id, label: c.is_active ? c.name : `${c.name} (inactive)` }));
  /** Active counterparties grouped by type, for <optgroup> pickers. */
  const groups = COUNTERPARTY_TYPES.map((t) => ({ label: COUNTERPARTY_TYPE_LABEL[t], items: all.filter((c) => c.is_active && c.counterparty_type === t) })).filter((g) => g.items.length > 0);
  const nameOf = (id: string | null | undefined) => (id ? (all.find((c) => c.id === id)?.name ?? id) : "");
  return { loading: q.isPending, filterOptions, groups, nameOf };
}

/** <option>s for a counterparty <select>, grouped by type. */
export function CounterpartyOptions({ groups }: { groups: ReturnType<typeof useCounterpartyOptions>["groups"] }) {
  return (
    <>
      {groups.map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </optgroup>
      ))}
    </>
  );
}

/* ---------- date presets relative to the business date ---------- */

export function futurePresets(t0: string): DateRangePreset[] {
  return [
    { label: "Next 7 days", from: addDays(t0, 1), to: addDays(t0, 7) },
    { label: "Next 30 days", from: addDays(t0, 1), to: addDays(t0, 30) },
    { label: "Next 90 days", from: addDays(t0, 1), to: addDays(t0, 90) },
    { label: "Next 12 months", from: addDays(t0, 1), to: addDays(t0, 365) },
  ];
}

export function mixedPresets(t0: string): DateRangePreset[] {
  return [
    { label: "Business date only", from: t0, to: t0 },
    { label: "Next 7 days", from: addDays(t0, 1), to: addDays(t0, 7) },
    { label: "Next 30 days", from: addDays(t0, 1), to: addDays(t0, 30) },
    { label: "Last 7 days", from: addDays(t0, -6), to: t0 },
    { label: "Last 30 days", from: addDays(t0, -29), to: t0 },
  ];
}

/* ---------- badges ---------- */

const DEAL_TONE: Record<DealStatus, Tone> = { PENDING: "accent", SETTLED: "positive", MATURED: "neutral", CANCELLED: "neutral", FAILED: "negative" };

export function DealStatusBadge({ status, locked }: { status: DealStatus; locked?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1">
      <Badge tone={DEAL_TONE[status]} dot>
        {DEAL_STATUS_LABEL[status]}
      </Badge>
      {locked && (status === "SETTLED" || status === "PENDING") && (
        <Tooltip content="Terms locked: cash flows have settled">
          <Lock className="size-3.5 text-fg-faint" aria-label="Terms locked" />
        </Tooltip>
      )}
    </span>
  );
}

export function CashFlowStatusBadge({ status, overdue }: { status: string; overdue?: boolean }) {
  if (overdue) return <Badge tone="warning" dot>Overdue</Badge>;
  const map: Record<string, [Tone, string]> = {
    PROJECTED: ["accent", "Projected"],
    SETTLED: ["positive", "Settled"],
    FAILED: ["negative", "Failed"],
    CANCELLED: ["neutral", "Cancelled"],
  };
  const [tone, label] = map[status] ?? ["neutral", status];
  return (
    <Badge tone={tone} dot>
      {label}
    </Badge>
  );
}

/** Money in or out. The arrow and word carry the meaning; colour stays neutral. */
export function FlowDirection({ direction }: { direction: "IN" | "OUT" }) {
  return direction === "IN" ? (
    <span className="inline-flex items-center gap-1 text-fg-muted">
      <ArrowDownLeft className="size-3.5 text-[var(--color-series-in)]" aria-hidden />
      In
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-fg-muted">
      <ArrowUpRight className="size-3.5 text-[var(--color-series-out)]" aria-hidden />
      Out
    </span>
  );
}

export function DealDirection({ direction }: { direction: "LEND" | "BORROW" }) {
  return <Badge>{direction === "LEND" ? "Lend" : "Borrow"}</Badge>;
}

/* ---------- writes ---------- */

/** The record a mutation acted on: an id, or a record carrying one. */
function idOf(args: unknown): string | number | undefined {
  if (typeof args === "string" || typeof args === "number") return args;
  if (args && typeof args === "object" && "id" in args) return (args as { id: string | number }).id;
  return undefined;
}

/**
 * A write that refreshes every cached view afterwards. One write can move
 * several screens at once (a settled flow changes balances, the deal and the
 * cash-flow totals), so refreshing everything keeps every open screen consistent.
 */
export function useWrite<TArgs, TResult>(fn: (args: TArgs) => Promise<TResult>, resource?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (result, args) => {
      // Store the record the server returned first, so an editor opened straight
      // after a save starts from the saved version rather than a stale copy
      // (which would remount mid-typing or conflict with the user's own save).
      if (resource && result && typeof result === "object" && "id" in result) {
        qc.setQueryData([resource, "detail", (result as { id: string }).id], result);
      }
      // A delete returns nothing: don't refetch the gone record's own queries
      // (detail, summary, history) while its drawer closes; they'd only 404.
      const deleted = result === undefined ? idOf(args) : undefined;
      void qc.invalidateQueries(deleted === undefined ? undefined : { predicate: (q) => !q.queryKey.includes(deleted) });
    },
  });
}

export function useCan() {
  const { can } = useSession();
  return { analyst: can("RISK_ANALYST"), admin: can("ADMIN") };
}
