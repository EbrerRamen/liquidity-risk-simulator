/**
 * Auth API (TECHNICAL_PLAN §4.2, §4.3). The refresh token is an httpOnly,
 * SameSite=Strict cookie scoped to /api/v1/auth, so scripts never see it:
 * these calls only carry it.
 */
import { call, callVoid, http, type Schemas } from "./client";

export type TokenResponse = Schemas["TokenResponse"];

/** Refresh needs a header a cross-site form can't send (§4.2). */
const CSRF = { "X-Requested-With": "XMLHttpRequest" };

export const authApi = {
  login: (email: string, password: string): Promise<TokenResponse> => call(http.POST("/api/v1/auth/login", { body: { email, password } })),
  refresh: (): Promise<TokenResponse> => call(http.POST("/api/v1/auth/refresh", { params: { header: CSRF } })),
  logout: (): Promise<void> => callVoid(http.POST("/api/v1/auth/logout")),
  me: (): Promise<Schemas["SessionUser"]> => call(http.GET("/api/v1/auth/me")),
};
