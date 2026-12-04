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
  return (await res.json()) as T;
}

/**
 * The company record. One row per tenant.
 *
 * Every statutory reference is nullable because a new tenant has none until
 * somebody enters them. The payslip header already reads legal_name; the other
 * fields exist so the employer's PAYE, UIF, SDL and COIDA numbers can appear on
 * a document an accountant would accept.
 */
export type Company = {
  id: string;
  legal_name: string;
  trading_name: string | null;
  registration_number: string | null;
  tax_number: string | null;
  paye_reference: string | null;
  uif_reference: string | null;
  sdl_reference: string | null;
  coida_reference: string | null;
  address: string | null;
  country_code: string;
  currency: string;
  default_timezone: string;
  settings: Record<string, unknown>;
  row_version: number;
};

/**
 * CompanyPatchIn requires row_version. The backend uses it for optimistic
 * concurrency: a stale value is refused rather than silently overwriting a
 * change another administrator made.
 */
export type CompanyPatchIn = {
  legal_name?: string;
  trading_name?: string | null;
  registration_number?: string | null;
  tax_number?: string | null;
  paye_reference?: string | null;
  uif_reference?: string | null;
  sdl_reference?: string | null;
  coida_reference?: string | null;
  address?: string | null;
  currency?: string;
  default_timezone?: string;
  settings?: Record<string, unknown>;
  row_version: number;
};

export const companyApi = {
  get: () => req<Company>("GET", "/company"),
  patch: (b: CompanyPatchIn) => req<Company>("PATCH", "/company", b),
};