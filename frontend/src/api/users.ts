/** User management API (TECHNICAL_PLAN §4.3): GET/POST /users, PATCH /users/{id}. ADMIN only. */
import { call, http, type QueryOf, type Schemas } from "./client";
import type { Page } from "./types";

export type UserFilters = QueryOf<"/api/v1/users">;
export type UserStatus = NonNullable<UserFilters["status"]>;
/**
 * `failed_login_count`: failed sign-ins since the last success or lock (§4.2: 5
 * attempts lock the account). `locked_until` is set while the account is locked.
 */
export type UserItem = Schemas["UserItem"];
export type User = Schemas["UserOut"];
/** The initial password needs at least 12 characters (§4.2). */
export type UserCreateInput = Schemas["UserCreate"];
/** Email is the sign-in name and stays fixed. */
export type UserUpdateInput = Schemas["UserPatch"];

export const PASSWORD_MIN_LENGTH = 12;

export const usersApi = {
  list: (f: UserFilters): Promise<Page<UserItem>> => call(http.GET("/api/v1/users", { params: { query: f } })),
  get: (id: string): Promise<User> => call(http.GET("/api/v1/users/{id}", { params: { path: { id } } })),
  create: (input: UserCreateInput): Promise<User> => call(http.POST("/api/v1/users", { body: input })),
  update: (id: string, patch: UserUpdateInput): Promise<User> => call(http.PATCH("/api/v1/users/{id}", { params: { path: { id } }, body: patch })),
};
