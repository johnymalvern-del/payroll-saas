import { getAccessToken } from "./client";
import { getTenantSlug } from "./tenant";

const BASE = "/api/v1/payroll/statutory";

/**
 * An API error carrying the server's machine-readable code.
 *
 * The statutory endpoints return `statutory_apply_refused` with 409 for an
 * overlap or version mismatch and 422 for a malformed document. Those need
 * different messages: one means "end-date the old table first", the other means
 * "fix the numbers".
 */
export class StatutoryApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "StatutoryApiError";
    this.code = code;
    this.status = status;
  }
}

export type StatutoryTable = {
  id: string;
  country_code: string;
  table_type: string;
  version: string;
  tax_year: string | null;
  source_document: string | null;
  source_url: string | null;
  source_date: string | null;
  effective_from: string;
  effective_to: string;
  is_active: boolean;
  row_count: number;
};

export type StatutoryRow = {
  row_key: string;
  row_data: Record<string, unknown>;
  sort_order: number;
};

export type StatutoryTableDetail = StatutoryTable & { rows: StatutoryRow[] };

export type StatutoryDiff = {
  action: string;
  replaced_version: string | null;
  summary: Record<string, unknown>;
};

export type ValidateResult = {
  ok: boolean;
  errors: string[];
  diff: StatutoryDiff | null;
};

export type ApplyResult = {
  table_id: string;
  version: string;
  table_type: string;
  effective_from: string;
  effective_to: string;
  diff: StatutoryDiff | null;
};

function headers(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  const slug = getTenantSlug();
  if (slug) h["X-Tenant-Slug"] = slug;
  const tok = getAccessToken();
  if (tok) h["Authorization"] = `Bearer ${tok}`;
  return h;
}

async function toError(res: Response): Promise<StatutoryApiError> {
  const body = await res.json().catch(() => ({}));
  const err = (body as { error?: { code?: string; message?: string } })?.error;
  return new StatutoryApiError(
    err?.code ?? "request_failed",
    err?.message ?? `HTTP ${res.status}`,
    res.status,
  );
}

export async function listStatutoryTables(
  onDate?: string,
): Promise<StatutoryTable[]> {
  const url = onDate ? `${BASE}/tables?on_date=${onDate}` : `${BASE}/tables`;
  const res = await fetch(url, { credentials: "include", headers: headers() });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as StatutoryTable[];
}

export async function getStatutoryTable(
  tableId: string,
): Promise<StatutoryTableDetail> {
  const res = await fetch(`${BASE}/tables/${tableId}`, {
    credentials: "include",
    headers: headers(),
  });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as StatutoryTableDetail;
}

export async function validateStatutoryDocument(
  doc: Record<string, unknown>,
): Promise<ValidateResult> {
  const res = await fetch(`${BASE}/validate`, {
    method: "POST",
    credentials: "include",
    headers: headers(),
    body: JSON.stringify({ doc }),
  });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as ValidateResult;
}

export async function applyStatutoryDocument(
  doc: Record<string, unknown>,
  typedVersion: string,
): Promise<ApplyResult> {
  const res = await fetch(`${BASE}/apply`, {
    method: "POST",
    credentials: "include",
    headers: headers(),
    body: JSON.stringify({ doc, typed_version: typedVersion }),
  });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as ApplyResult;
}

export async function endDateStatutoryTable(
  tableId: string,
  newEndDate: string,
): Promise<StatutoryTable> {
  const res = await fetch(`${BASE}/${tableId}/end-date`, {
    method: "POST",
    credentials: "include",
    headers: headers(),
    body: JSON.stringify({ new_end_date: newEndDate }),
  });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as StatutoryTable;
}

export type StatutoryCoverageRow = {
  table_type: string;
  label: string;
  status: "ok" | "expiring_soon" | "missing";
  requires: boolean;
  version: string | null;
  effective_from: string | null;
  effective_to: string | null;
  days_remaining: number | null;
  source_document: string | null;
  source_date: string | null;
  row_count: number;
};

export type StatutoryCoverage = {
  country_code: string;
  on_date: string;
  ready: boolean;
  warn_days: number;
  missing: string[];
  expiring_soon: string[];
  tables: StatutoryCoverageRow[];
};

export async function fetchCoverage(onDate?: string): Promise<StatutoryCoverage> {
  const url = onDate
    ? `${BASE}/coverage?on_date=${onDate}`
    : `${BASE}/coverage`;
  const res = await fetch(url, { credentials: "include", headers: headers() });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as StatutoryCoverage;
}
