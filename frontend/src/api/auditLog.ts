/**
 * Audit log API (TECHNICAL_PLAN §4.3): GET /audit-logs, ADMIN only. The log is
 * append-only and large, so it pages by cursor rather than page number (§4.1).
 */
import { call, http, type QueryOf, type Schemas } from "./client";

export const AUDIT_ACTIONS = ["CREATE", "UPDATE", "DELETE", "CANCEL", "SETTLE", "FAIL", "EXPORT", "LOGIN", "LOGIN_FAILED"] as const;
export type AuditAction = Schemas["AuditAction"];

// The type-check fails here if the list and the API disagree.
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
const _sameActions: Same<(typeof AUDIT_ACTIONS)[number], AuditAction> = true;
void _sameActions;

export const AUDIT_ACTION_LABEL: Record<AuditAction, string> = {
  CREATE: "Created",
  UPDATE: "Updated",
  DELETE: "Deleted",
  CANCEL: "Cancelled",
  SETTLE: "Settled",
  FAIL: "Failed settlement",
  EXPORT: "Exported",
  LOGIN: "Signed in",
  LOGIN_FAILED: "Sign-in failed",
};

/** Entity types that appear in the trail, with where each record lives in the app. */
export const AUDIT_ENTITY_TYPES: readonly { value: string; label: string; path?: string }[] = [
  { value: "counterparty", label: "Counterparty", path: "/data/counterparties" },
  { value: "deal", label: "MM deal", path: "/data/deals" },
  { value: "cash flow", label: "Cash flow", path: "/data/cash-flows" },
  { value: "funding source", label: "Funding source", path: "/data/funding-sources" },
  { value: "liquid asset", label: "Liquid asset", path: "/data/liquid-assets" },
  { value: "cash account", label: "Cash account", path: "/data/cash-accounts" },
  { value: "currency exposure", label: "Currency exposure", path: "/data/currency-exposures" },
  { value: "fx rate", label: "FX rate" },
  { value: "user", label: "User", path: "/admin/users" },
  { value: "settings", label: "Settings" },
  { value: "seed run", label: "Seed run" },
];

/**
 * `actor_user_id` is null for actions without a signed-in user, such as a failed
 * sign-in. `changes` is the field-level diff: `{ field: [before, after] }`.
 */
export type AuditEntry = Omit<Schemas["AuditEntry"], "changes"> & { changes: Record<string, [unknown, unknown]> | null };

/** Comma-separated actors, actions and entity types; `from`/`to` are inclusive UTC dates. */
export type AuditFilters = QueryOf<"/api/v1/audit-logs">;

/** Cursor page: pass `next_cursor` back as `cursor` for older entries; null at the end. */
export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}

export const auditLogApi = {
  list: (f: AuditFilters): Promise<CursorPage<AuditEntry>> =>
    call(http.GET("/api/v1/audit-logs", { params: { query: f } })) as Promise<CursorPage<AuditEntry>>,
};
