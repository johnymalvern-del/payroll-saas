import { getAccessToken } from "./client";
import { getTenantSlug } from "./tenant";

const BASE = "/api/v1";

function authHeaders(json = true): Record<string, string> {
  const h: Record<string, string> = {};
  if (json) h["Content-Type"] = "application/json";
  const slug = getTenantSlug();
  if (slug) h["X-Tenant-Slug"] = slug;
  const tok = getAccessToken();
  if (tok) h["Authorization"] = `Bearer ${tok}`;
  return h;
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method,
    credentials: "include",
    headers: authHeaders(body !== undefined),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(
      (err as { error?: { message?: string } })?.error?.message ??
        `HTTP ${res.status}`,
    );
  }
  const text = await res.text();
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

/**
 * What GET /api/v1/payroll/settings actually returns.
 *
 * Read from PayrollSettingsOut. Note what is NOT here: formula_acks, updated_at,
 * updated_by_user_id, and id. The database has those columns, but the endpoint
 * does not serialise them, so the screen must not pretend to read them.
 *
 * Money arrives as a JSON string because the column is Numeric, and the type
 * allows either form rather than assuming one.
 */
export type PayrollSettings = {
  row_version: number;

  age_reference_date: string | null;
  sdl_applies: boolean | null;
  net_pay_floor: string | number;
  unpaid_day_behaviour: string | null;
  unpaid_day_formula_code: string | null;
  public_holiday_unworked_monthly: string | null;
  public_holiday_paid: boolean | null;
  leave_authoritative_source: string | null;
  monthly_hourly_derivation_formula_code: string | null;
  leave_earning_for_monthly: boolean | null;
  leave_escalation_days: number | null;
  leave_cycle_fixed_anchor: string | null;
  advance_max_pct: string | number | null;
  advance_hard_cap: string | number | null;
  net_estimate_method: string | null;

  /** dict[str, str] in the response: attendance outcome -> earning type code. */
  attendance_earning_map: Record<string, string>;
  /** list[str] in the response, though the column is jsonb. */
  sick_leave_codes: string[];

  demo_values: boolean;
  last_accrual_run_at: string | null;
};

/**
 * The writable subset. Mirrors PayrollSettingsPatchIn exactly, and row_version is
 * required by the server -- a stale value is refused rather than silently
 * overwriting another administrator's change.
 *
 * attendance_earning_map and sick_leave_codes ARE writable by the API. They are
 * not rendered here because they need a structured editor; if a future screen
 * sends them, this type permits it.
 */
export type PayrollSettingsPatch = {
  row_version: number;
  age_reference_date?: string | null;
  sdl_applies?: boolean | null;
  net_pay_floor?: string | number | null;
  attendance_earning_map?: Record<string, string> | null;
  unpaid_day_behaviour?: string | null;
  unpaid_day_formula_code?: string | null;
  public_holiday_unworked_monthly?: string | null;
  public_holiday_paid?: boolean | null;
  leave_authoritative_source?: string | null;
  monthly_hourly_derivation_formula_code?: string | null;
  leave_earning_for_monthly?: boolean | null;
  leave_escalation_days?: number | null;
  leave_cycle_fixed_anchor?: string | null;
  advance_max_pct?: string | number | null;
  advance_hard_cap?: string | number | null;
  sick_leave_codes?: string[] | null;
  net_estimate_method?: string | null;
  demo_values?: boolean | null;
};

export const payrollSettingsApi = {
  get: () => req<PayrollSettings>("GET", "/payroll/settings"),
  patch: (b: PayrollSettingsPatch) =>
    req<PayrollSettings>("PATCH", "/payroll/settings", b),
};