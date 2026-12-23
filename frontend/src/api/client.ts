/**
 * The typed API client (TECHNICAL_PLAN §1.6, §4.1). Paths, parameters and
 * bodies are checked against `schema.ts`, generated from the backend's OpenAPI
 * document (`npm run gen:api`).
 *
 * - Same origin: Vite proxies `/api` to the backend in development.
 * - The access token lives in memory only (D9). AuthProvider sets it and
 *   provides `refresh`, so a request that meets an expired token refreshes
 *   once and retries.
 * - Every failure becomes an ApiError carrying the problem+json body.
 */
import createClient from "openapi-fetch";
import { ApiError, type Problem } from "./problem";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

/** Query parameters of a GET path, as the generated types describe them. */
export type QueryOf<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer Q } } } ? NonNullable<Q> : never;

let accessToken: string | null = null;
let refresher: (() => Promise<boolean>) | null = null;

export const apiSession = {
  setAccessToken(token: string | null): void {
    accessToken = token;
  },
  /** Called on a 401 outside /auth: resolves true once a new access token is set. */
  setRefresher(fn: (() => Promise<boolean>) | null): void {
    refresher = fn;
  },
};

const withToken = (req: Request): Request => {
  if (accessToken) req.headers.set("Authorization", `Bearer ${accessToken}`);
  return req;
};

async function sessionFetch(req: Request): Promise<Response> {
  const retryable = refresher !== null && !new URL(req.url).pathname.startsWith("/api/v1/auth/");
  const spare = retryable ? req.clone() : null;
  const res = await fetch(withToken(req));
  if (res.status !== 401 || !spare || !refresher) return res;
  return (await refresher()) ? fetch(withToken(spare)) : res;
}

/** Drop empty filters, so `?q=&currency_code=` means "no filter", as the screens intend. */
function cleanQuery(query: Record<string, unknown>): URLSearchParams {
  const out = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    out.set(k, String(v));
  }
  return out;
}

export const http = createClient<paths>({
  baseUrl: "",
  fetch: sessionFetch,
  credentials: "same-origin",
  querySerializer: (q) => cleanQuery(q as Record<string, unknown>).toString(),
});

/* ---------- errors ---------- */

function isProblem(body: unknown): body is Problem {
  return typeof body === "object" && body !== null && "title" in body && "status" in body;
}

function problemFrom(res: Response, body: unknown): ApiError {
  if (isProblem(body)) return new ApiError(body);
  // Not from the API itself: typically the dev proxy reporting the backend as down.
  const down = res.status === 502 || res.status === 503 || res.status === 504;
  return new ApiError({
    type: down ? "https://lrs.local/problems/unavailable" : "about:blank",
    title: down ? "Server unavailable" : res.statusText || `HTTP ${res.status}`,
    status: res.status,
    detail: down ? "The API isn't responding. Check that the backend is running." : undefined,
    request_id: res.headers.get("X-Request-ID") ?? undefined,
  });
}

function unreachable(cause: unknown): ApiError {
  const err = new ApiError({
    type: "https://lrs.local/problems/unavailable",
    title: "Server unavailable",
    status: 503,
    detail: "Couldn't reach the API. Check your connection and that the backend is running.",
  });
  err.cause = cause;
  return err;
}

interface FetchResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** Await an `http.*` call: its data on success, an ApiError otherwise. */
export async function call<T>(request: Promise<FetchResult<T>>): Promise<T> {
  let r: FetchResult<T>;
  try {
    r = await request;
  } catch (e) {
    throw unreachable(e);
  }
  if (!r.response.ok) throw problemFrom(r.response, r.error);
  return r.data as T;
}

/** For 204 responses (DELETE, logout). */
export async function callVoid(request: Promise<FetchResult<unknown>>): Promise<void> {
  await call(request);
}

/* ---------- CSV exports ---------- */

export interface CsvFile {
  filename: string;
  csv: string;
  rows: number;
}

type CsvPath = { [P in keyof paths]: P extends `${string}/export.csv` ? P : never }[keyof paths];

/** GET an `export.csv` endpoint: the file itself, its name and its row count (§4.1). */
export async function exportCsv<P extends CsvPath>(path: P, query: QueryOf<P>): Promise<CsvFile> {
  const { page: _page, page_size: _size, ...filters } = query as Record<string, unknown>;
  const qs = cleanQuery(filters).toString();
  let res: Response;
  try {
    res = await sessionFetch(new Request(path + (qs ? `?${qs}` : ""), { credentials: "same-origin" }));
  } catch (e) {
    throw unreachable(e);
  }
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => undefined);
    throw problemFrom(res, body);
  }
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? path.split("/").at(-2) + ".csv";
  return { filename, csv: await res.text(), rows: Number(res.headers.get("X-Row-Count") ?? 0) };
}
