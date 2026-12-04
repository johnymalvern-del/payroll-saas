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
  // DELETE and some PUTs return 204 with no body. Calling .json() on an empty
  // body throws, which would report a successful delete as a failure.
  if (res.status === 204 || res.headers.get("content-length") === "0") {
    return undefined as T;
  }
  const text = await res.text();
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

/**
 * A login account.
 *
 * `row_version` is required on every PATCH: the backend refuses a stale value
 * rather than overwriting a change another administrator made.
 */
export type User = {
  id: string;
  username: string;
  employee_id: string | null;
  role: string;
  is_active: boolean;
  must_change_password: boolean;
  last_login_at: string | null;
  row_version: number;
};

export type UserListOut = {
  items: User[];
  next_cursor?: string | null;
  total?: number | null;
};

export type UserCreateIn = {
  username: string;
  password: string;
  role: string;
  employee_id?: string | null;
  is_active?: boolean;
};

export type UserPatchIn = {
  row_version: number;
  username?: string;
  password?: string;
  role?: string;
  employee_id?: string | null;
  is_active?: boolean;
  must_change_password?: boolean;
};

/**
 * The three scope kinds the backend accepts. This is not a guess: the API
 * rejects anything else with
 *     scope_type must be one of ('site', 'branch', 'department')
 * Keep this list in step with that message.
 */
export type ScopeType = "site" | "branch" | "department";

export type ScopeOut = {
  id: string;
  scope_type: string;
  scope_id: string;
};

export type ScopeListOut = { items: ScopeOut[] };

export type ScopeItemIn = {
  scope_type: ScopeType;
  scope_id: string;
};

export type ScopeReplaceIn = { items: ScopeItemIn[] };

export const usersApi = {
  list: () => req<UserListOut>("GET", "/users"),
  create: (b: UserCreateIn) => req<User>("POST", "/users", b),
  patch: (id: string, b: UserPatchIn) => req<User>("PATCH", `/users/${id}`, b),
  remove: (id: string) => req<void>("DELETE", `/users/${id}`),
  getScopes: (id: string) => req<ScopeListOut>("GET", `/users/${id}/scopes`),
  /**
   * PUT replaces the entire set. Sending [] clears every scope; there is no
   * partial update, so the caller must send the full desired list.
   */
  putScopes: (id: string, b: ScopeReplaceIn) =>
    req<ScopeListOut>("PUT", `/users/${id}/scopes`, b),
};