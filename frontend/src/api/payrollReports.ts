import { getAccessToken } from "./client";
import { getTenantSlug } from "./tenant";

const BASE = "/api/v1/payroll";

export class ReportsApiError extends Error {
  readonly code: string;
  readonly status: number;
  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ReportsApiError";
    this.code = code;
    this.status = status;
  }
}

export type PayPeriod = {
  id: string;
  period_key: string;
  start_date: string;
  end_date: string;
  pay_date: string;
  status: string;
};

export type PayrollSummary = {
  pay_period_id: string;
  period_name: string | null;
  start_date: string | null;
  end_date: string | null;
  headcount: number;
  gross: string;
  pre_tax_deductions: string;
  taxable_income: string;
  paye: string;
  uif_employee: string;
  other_deductions: string;
  reimbursements: string;
  net: string;
  uif_employer: string;
  sdl: string;
  employer_other_costs: string;
  employer_total_cost: string;
  employee_deductions_total: string;
};

export type EmployeeEarningsRow = {
  employee_id: string;
  employee_code: string;
  employee_name: string;
  gross: string;
  paye: string;
  uif_employee: string;
  other_deductions: string;
  net: string;
  employer_total_cost: string;
};

export type DeductionBreakdownRow = {
  code: string;
  label: string;
  total: string;
  employee_count: number;
};

export type StatutoryLiability = {
  paye: string;
  uif_employee: string;
  uif_employer: string;
  uif_total: string;
  sdl: string;
  total_liability: string;
  payslip_count: number;
};

export type ReconciliationCheck = {
  name: string;
  description: string;
  left: string;
  right: string;
  difference: string;
  ok: boolean;
};

export type Reconciliation = {
  pay_period_id: string;
  payslip_count: number;
  checks: ReconciliationCheck[];
  all_ok: boolean;
  warnings: string[];
};

function headers(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  const slug = getTenantSlug();
  if (slug) h["X-Tenant-Slug"] = slug;
  const tok = getAccessToken();
  if (tok) h["Authorization"] = `Bearer ${tok}`;
  return h;
}

async function toError(res: Response): Promise<ReportsApiError> {
  const body = await res.json().catch(() => ({}));
  const err = (body as { error?: { code?: string; message?: string } })?.error;
  return new ReportsApiError(
    err?.code ?? "request_failed",
    err?.message ?? `HTTP ${res.status}`,
    res.status,
  );
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    credentials: "include",
    headers: headers(),
  });
  if (!res.ok) throw await toError(res);
  return (await res.json()) as T;
}

export async function listPayPeriods(): Promise<PayPeriod[]> {
  // The pay-periods router returns either a bare list or a paged envelope
  // depending on how it was called; normalise both so the selector cannot break
  // on a shape change.
  const body = await get<PayPeriod[] | { items?: PayPeriod[] }>(
    "/pay-periods?limit=100",
  );
  if (Array.isArray(body)) return body;
  return body.items ?? [];
}

export function fetchSummary(periodId: string): Promise<PayrollSummary> {
  return get<PayrollSummary>(`/reports/summary?pay_period_id=${periodId}`);
}

export function fetchEmployeeEarnings(
  periodId: string,
): Promise<EmployeeEarningsRow[]> {
  return get<EmployeeEarningsRow[]>(
    `/reports/employee-earnings?pay_period_id=${periodId}`,
  );
}

export function fetchDeductions(
  periodId: string,
): Promise<DeductionBreakdownRow[]> {
  return get<DeductionBreakdownRow[]>(
    `/reports/deductions?pay_period_id=${periodId}`,
  );
}

export function fetchStatutory(periodId: string): Promise<StatutoryLiability> {
  return get<StatutoryLiability>(`/reports/statutory?pay_period_id=${periodId}`);
}

export function fetchReconciliation(periodId: string): Promise<Reconciliation> {
  return get<Reconciliation>(
    `/reports/reconciliation?pay_period_id=${periodId}`,
  );
}