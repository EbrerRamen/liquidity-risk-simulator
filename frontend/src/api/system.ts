/**
 * System API (TECHNICAL_PLAN §4.3): GET /system/info for every signed-in user,
 * GET and PATCH /system/settings for admins. The settings row holds the
 * simulation business date (A8) and the minimum liquidity buffer (§5.8).
 */
import type { SystemInfo } from "@/app/session";
import { call, http, type Schemas } from "./client";

/**
 * `business_date` is T0 for every as-of calculation. `base_currency` is fixed at
 * seeding. `min_liquidity_buffer` is B_min in the base currency (§5.8).
 * `earliest_business_date` is the latest date with recorded activity, so the
 * business date can't move before it; null when there is no activity yet.
 */
export type AppSettings = Schemas["AppSettingsOut"];
export type AppSettingsPatch = Schemas["AppSettingsPatch"];

export const systemApi = {
  info: async (): Promise<SystemInfo> => {
    const d = await call(http.GET("/api/v1/system/info"));
    return { version: d.version, businessDate: d.business_date, baseCurrency: d.base_currency, synthetic: d.synthetic, llmAvailable: d.llm_available };
  },
  settings: (): Promise<AppSettings> => call(http.GET("/api/v1/system/settings")),
  updateSettings: (patch: AppSettingsPatch): Promise<AppSettings> => call(http.PATCH("/api/v1/system/settings", { body: patch })),
};
