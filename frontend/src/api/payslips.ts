import { absoluteUrl, wrappedFetch } from "./client";

/** Money arrives as a decimal string from Pydantic; never parse with Number(). */

export type PayslipOut = {
  id: string;
  payroll_run_id: string;
  pay_period_id: string;
  employee_id: string;
  revision: number;
  status: string;
  gross: string;
  pre_tax_deductions: string;
  taxable_income: string;
  paye: string;
  uif_employee: string;
  uif_employer: string;
  sdl: string;
  other_deductions: string;
  reimbursements: string;
  net: string;
  /** uif_employer, sdl, and employer_other when an employer match is set. */
  employer_costs: Record<string, string>;
  pdf_object_key: string | null;
  predecessor_payslip_id: string | null;
  computed_at: string;
};

export type PayslipLineOut = {
  id: string;
  line_type: string;
  step: string;
  sort_order: number;
  label: string;
  units: string | null;
  unit_type: string | null;
  base_amount: string | null;
  rate: string | null;
  amount: string;
  source_ref: Record<string, unknown>;
};

export type PayslipExplainEmployeeOut = {
  id: string;
  employee_code: string;
  first_name: string;
  last_name: string;
  job_title: string | null;
  pay_basis: string;
  pay_frequency: string;
};

export type PayslipExplainPeriodOut = {
  id: string;
  period_key: string;
  start_date: string;
  end_date: string;
  pay_date: string;
  status: string;
};

export type PayslipExplainEmployerOut = {
  legal_name: string;
  trading_name: string | null;
  registration_number: string | null;
  paye_reference: string | null;
  uif_reference: string | null;
  sdl_reference: string | null;
  coida_reference: string | null;
  site_name: string | null;
  branch_name: string | null;
  department_name: string | null;
};

export type PayslipExplainOut = {
  payslip: PayslipOut;
  employee: PayslipExplainEmployeeOut;
  employer: PayslipExplainEmployerOut;
  pay_period: PayslipExplainPeriodOut;
  lines: PayslipLineOut[];
  snapshot: Record<string, unknown>;
  calculation_context: Record<string, unknown>;
};

export type PayslipListOut = {
  items: PayslipOut[];
  next_cursor: string | null;
};

export class PayslipApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

/**
 * Builds an absolute URL and wraps it in a Request.
 *
 * wrappedFetch takes a Request -- client.ts calls `new Request(req)` on it --
 * and `new Request("/path")` throws in jsdom and Node >=18. absoluteUrl exists
 * for that reason, so the two steps belong together in one place rather than
 * repeated at every call site.
 */
function asRequest(path: string): Request {
  return new Request(absoluteUrl(path));
}

async function toError(res: Response): Promise<PayslipApiError> {
  let code = "request_failed";
  let message = `Request failed (${res.status})`;
  try {
    const body: unknown = await res.json();
    if (typeof body === "object" && body !== null) {
      const rec = body as Record<string, unknown>;
      const c = rec.code;
      const m = rec.message;
      const d = rec.detail;
      if (typeof c === "string") code = c;
      if (typeof m === "string") message = m;
      else if (typeof d === "string") message = d;
    }
  } catch {
    /* non-JSON error body: keep the status-derived message */
  }
  return new PayslipApiError(res.status, code, message);
}

export async function listPayslips(params?: {
  payPeriodId?: string;
  employeeId?: string;
  status?: string;
}): Promise<PayslipListOut> {
  const q = new URLSearchParams();
  if (params?.payPeriodId) q.set("pay_period_id", params.payPeriodId);
  if (params?.employeeId) q.set("employee_id", params.employeeId);
  if (params?.status) q.set("status", params.status);
  const qs = q.toString();
  const url = absoluteUrl(
    `/api/v1/payroll/payslips${qs ? `?${qs}` : ""}`,
  );
  const res = await wrappedFetch(asRequest(url));
  if (!res.ok) throw await toError(res);
  return (await res.json()) as PayslipListOut;
}

export async function getPayslipExplain(
  payslipId: string,
): Promise<PayslipExplainOut> {
  const res = await wrappedFetch(
    asRequest(`/api/v1/payroll/payslips/${payslipId}/explain`),
  );
  if (!res.ok) throw await toError(res);
  return (await res.json()) as PayslipExplainOut;
}

/**
 * Downloads the PDF through the authenticated fetch, not a plain link.
 *
 * The endpoint requires PAYSLIP_VIEW and a bearer token, so an <a href> would
 * return 401 rather than a file. Fetching a blob and clicking a temporary object
 * URL keeps the request on the same authenticated path as every other call.
 */
export async function downloadPayslipPdf(
  payslipId: string,
  filename: string,
): Promise<void> {
  const res = await wrappedFetch(
    asRequest(`/api/v1/payroll/payslips/${payslipId}/pdf`),
  );
  if (!res.ok) throw await toError(res);
  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}