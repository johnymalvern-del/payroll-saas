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
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

export type Position = {
  id: string;
  name: string;
  code: string;
  department_id: string | null;
  is_active: boolean;
  row_version: number;
  created_at: string;
  updated_at: string;
};

export type PositionList = {
  items: Position[];
  next_cursor: string | null;
  total: number | null;
};

export type PositionCreate = {
  name: string;
  code: string;
  department_id?: string | null;
};

/**
 * row_version is required. The server refuses a PATCH that carries a stale
 * version with 409 record_changed, rather than silently overwriting another
 * administrator's edit.
 */
export type PositionPatch = {
  row_version: number;
  name?: string;
  code?: string;
  department_id?: string | null;
  is_active?: boolean;
};

export const positionsApi = {
  list: (params?: { q?: string; active_only?: boolean; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.active_only) qs.set("active_only", "true");
    if (params?.limit) qs.set("limit", String(params.limit));
    const suffix = qs.toString() ? `?${qs}` : "";
    return req<PositionList>("GET", `/positions${suffix}`);
  },
  get: (id: string) => req<Position>( "GET", `/positions/${id}`),
  create: (b: PositionCreate) => req<Position>("POST", "/positions", b),
  patch: (id: string, b: PositionPatch) =>
    req<Position>("PATCH", `/positions/${id}`, b),
  remove: (id: string) => req<void>("DELETE", `/positions/${id}`),
};