import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import {
  Alert,
  Badge,
  Button,
  Center,
  Group,
  Loader,
  Stack,
  Text,
} from "@mantine/core";
import {
  PayslipApiError,
  downloadPayslipPdf,
  getPayslipExplain,
  type PayslipExplainOut,
  type PayslipLineOut,
} from "../../api/payslips";
import "./payslip.css";

/**
 * Formats a decimal string as ZAR without going through Number arithmetic.
 *
 * Money arrives as strings ("30940.00"). Parsing to Number and reformatting
 * risks binary rounding, and this is a payroll document -- the figure must be
 * the figure the backend computed. Grouping is applied to the string directly.
 */
function money(value: string | null): string {
  if (value === null || value === "") return "—";
  const negative = value.startsWith("-");
  const body = negative ? value.slice(1) : value;
  const [whole, frac = "00"] = body.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return `${negative ? "-" : ""}R ${grouped}.${frac.padEnd(2, "0").slice(0, 2)}`;
}

/** Plain number with thousands separators, no currency symbol. */
function num(value: string | null, decimals = 2): string {
  if (value === null || value === "") return "—";
  const [whole, frac = ""] = value.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return decimals === 0
    ? grouped
    : `${grouped}.${frac.padEnd(decimals, "0").slice(0, decimals)}`;
}

/** Sums decimal strings exactly, by scaling to integer cents. */
function sumStrings(values: string[]): string {
  let cents = 0;
  for (const v of values) {
    const clean = v.trim();
    if (clean === "") continue;
    const negative = clean.startsWith("-");
    const body = negative ? clean.slice(1) : clean;
    const [whole, frac = ""] = body.split(".");
    // The sign applies to the whole value. Applying it only to the cents
    // turned -25468.48 into +25,467.52 and made a correct payslip fail its own
    // arithmetic check.
    let n = Number(whole) * 100 + Number((frac + "00").slice(0, 2));
    if (negative) n = -n;
    cents += n;
  }
  const neg = cents < 0;
  const abs = Math.abs(cents);
  return `${neg ? "-" : ""}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, "0")}`;
}

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

function monthYear(iso: string): string {
  const [y, m] = iso.split("-");
  const idx = Number(m) - 1;
  return `${MONTHS[idx] ?? iso} ${y}`;
}

function longDate(iso: string): string {
  const [y, m, d] = iso.split("-");
  const idx = Number(m) - 1;
  return `${Number(d)} ${MONTHS[idx] ?? m} ${y}`;
}

function statusColor(status: string): string {
  if (status === "current") return "approved";
  if (status === "preview") return "pending";
  return "gray";
}

type Grouped = {
  earnings: PayslipLineOut[];
  preTax: PayslipLineOut[];
  /** Deductions imposed by law -- UIF (employee). Rendered once, from the line. */
  statutory: PayslipLineOut[];
  otherDeductions: PayslipLineOut[];
  tax: PayslipLineOut[];
  employer: PayslipLineOut[];
};

function group(lines: PayslipLineOut[]): Grouped {
  const out: Grouped = {
    earnings: [],
    preTax: [],
    statutory: [],
    otherDeductions: [],
    tax: [],
    employer: [],
  };
  for (const l of lines) {
    if (l.line_type === "earning") out.earnings.push(l);
    else if (l.line_type === "tax") out.tax.push(l);
    else if (l.line_type === "employer_cost") out.employer.push(l);
    else if (l.line_type === "deduction") {
      if (l.step === "pre_tax") out.preTax.push(l);
      else if (l.step === "statutory") out.statutory.push(l);
      else out.otherDeductions.push(l);
    }
  }
  return out;
}

function smokeSource(data: PayslipExplainOut): string | null {
  const ctx = data.calculation_context;
  const stat = ctx["statutory"] ?? ctx["tax_source"] ?? null;
  if (typeof stat === "string" && stat.toUpperCase().includes("SMOKE")) {
    return stat;
  }
  const version = ctx["source_version"];
  if (typeof version === "string" && version.toUpperCase().includes("SMOKE")) {
    return version;
  }
  const taxMethod = ctx["tax_method"];
  if (typeof taxMethod === "string" && taxMethod.toUpperCase().includes("SMOKE")) {
    return taxMethod;
  }
  return null;
}

export function PayslipDetailPage(): React.ReactElement {
  const { payslipId } = useParams<{ payslipId: string }>();
  const [data, setData] = useState<PayslipExplainOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    if (!payslipId) {
      setError("No payslip id in the URL");
      return;
    }
    setData(null);
    setError(null);
    getPayslipExplain(payslipId)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(
          e instanceof PayslipApiError
            ? e.message
            : e instanceof Error
              ? e.message
              : "Could not load this payslip",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [payslipId]);

  if (error !== null) {
    return (
      <Alert color="problem" title="Payslip unavailable" data-testid="payslip-error">
        {error}
      </Alert>
    );
  }

  if (data === null) {
    return (
      <Center mih={240}>
        <Loader data-testid="payslip-loading" />
      </Center>
    );
  }

  const { payslip, employee, employer, pay_period: period, lines } = data;
  const g = group(lines);

  const preTaxTotal = sumStrings(g.preTax.map((l) => l.amount));
  const taxTotal = sumStrings(g.tax.map((l) => l.amount));
  const statutoryTotal = sumStrings(g.statutory.map((l) => l.amount));
  const otherTotal = sumStrings(g.otherDeductions.map((l) => l.amount));
  const deductionTotal = sumStrings([
    preTaxTotal,
    taxTotal,
    statutoryTotal,
    otherTotal,
  ]);

  // gross - net + reimbursements must equal everything withheld from gross.
  // Comparing the rendered total against that identity makes the document
  // verify itself: a doubled line or a missed line shows up here instead of
  // being presented as fact.
  const impliedTotal = sumStrings([
    payslip.gross,
    `-${payslip.net}`,
    payslip.reimbursements,
  ]);
  const totalMatches = impliedTotal === deductionTotal;

  const employerOther = payslip.employer_costs["employer_other"] ?? "0.00";
  const ctc = sumStrings([payslip.gross, payslip.uif_employer, payslip.sdl, employerOther]);

  const smoke = smokeSource(data);

  const onDownload = (): void => {
    setDownloading(true);
    downloadPayslipPdf(payslip.id, `payslip-${employee.employee_code}-${period.period_key}.pdf`)
      .catch((e: unknown) => {
        setError(e instanceof Error ? e.message : "Download failed");
      })
      .finally(() => {
        setDownloading(false);
      });
  };

  return (
    <div className="payslip-screen">
      <div className="payslip-sheet" data-testid="payslip-sheet">
        {smoke !== null && (
          <div
            className="payslip-smoke"
            data-testid="payslip-smoke-banner"
            title={
              "The tax tables applied to this payslip contain illustrative " +
              "figures, not published South African rates. Every amount is " +
              "arithmetically correct and factually wrong. Replace the " +
              "statutory tables before relying on this document."
            }
          >
            <strong>Smoke-test rates</strong> — illustrative, not SARS. Figures
            are arithmetically correct and factually wrong.
          </div>
        )}

        <div className="payslip-head">
          <div>
            <div className="payslip-company">{employer.legal_name}</div>
            <div className="payslip-company-sub">
              {[employer.site_name, employer.branch_name, employer.department_name]
                .filter((x): x is string => x !== null && x !== "")
                .join(" · ") || "Employee remuneration statement"}
              <br />
              {period.start_date} to {period.end_date}
            </div>
          </div>
          <div>
            <div className="payslip-doc-title">Payslip</div>
            <div className="payslip-doc-meta">
              {monthYear(period.pay_date)}
              <br />
              Pay date {longDate(period.pay_date)}
              <br />
              Period {period.period_key}
            </div>
          </div>
        </div>

        <dl className="payslip-ident">
          <div>
            <dt>Employee</dt>
            <dd>
              {employee.first_name} {employee.last_name}
            </dd>
          </div>
          <div>
            <dt>Employee code</dt>
            <dd>{employee.employee_code}</dd>
          </div>
          <div>
            <dt>Basis</dt>
            <dd style={{ textTransform: "capitalize" }}>{employee.pay_basis}</dd>
          </div>
          <div>
            <dt>Frequency</dt>
            <dd style={{ textTransform: "capitalize" }}>{employee.pay_frequency}</dd>
          </div>
          {employee.job_title !== null && (
            <div>
              <dt>Job title</dt>
              <dd>{employee.job_title}</dd>
            </div>
          )}
          <div>
            <dt>Status</dt>
            <dd>
              <span className="payslip-pill">{payslip.status}</span>
            </dd>
          </div>
        </dl>

        <div className="payslip-section">
          <div className="payslip-section-title">Earnings</div>
          <table className="payslip-table">
            <thead>
              <tr>
                <th>Description</th>
                <th>Units</th>
                <th>Rate</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              {g.earnings.map((l) => (
                <tr key={l.id}>
                  <td>{l.label}</td>
                  <td className="num">
                    {l.units !== null
                      ? `${num(l.units)}${l.unit_type !== null ? ` ${l.unit_type}` : ""}`
                      : "—"}
                  </td>
                  <td className="num">{l.rate !== null ? money(l.rate) : "—"}</td>
                  <td className="num">{money(l.amount)}</td>
                </tr>
              ))}
              {g.earnings.length === 0 && (
                <tr>
                  <td>No earnings in this period</td>
                  <td className="num">—</td>
                  <td className="num">—</td>
                  <td className="num">{money("0.00")}</td>
                </tr>
              )}
              <tr className="payslip-subtotal">
                <td>Gross pay</td>
                <td />
                <td />
                <td className="num">{money(payslip.gross)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="payslip-section">
          <div className="payslip-section-title">Deductions</div>
          <table className="payslip-table">
            <thead>
              <tr>
                <th>Description</th>
                <th>Basis</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              {g.preTax.map((l) => (
                <tr key={l.id}>
                  <td>{l.label}</td>
                  <td>Pre-tax</td>
                  <td className="num">{money(l.amount)}</td>
                </tr>
              ))}
              {g.tax.map((l) => (
                <tr key={l.id}>
                  <td>{l.label}</td>
                  <td>Statutory</td>
                  <td className="num">{money(l.amount)}</td>
                </tr>
              ))}
              {g.statutory.length > 0 ? (
                g.statutory.map((l) => (
                  <tr key={l.id}>
                    <td>{l.label}</td>
                    <td>Statutory</td>
                    <td className="num">{money(l.amount)}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td>UIF (employee)</td>
                  <td>Statutory</td>
                  <td className="num">{money(payslip.uif_employee)}</td>
                </tr>
              )}
              {g.otherDeductions.map((l) => (
                <tr key={l.id}>
                  <td>{l.label}</td>
                  <td>Other</td>
                  <td className="num">{money(l.amount)}</td>
                </tr>
              ))}
              <tr className="payslip-subtotal">
                <td>Total deductions</td>
                <td />
                <td className="num">
                  {money(deductionTotal)}
                  {totalMatches ? null : " \u26a0"}
                </td>
              </tr>
            </tbody>
          </table>
          {totalMatches ? null : (
            <div
              className="payslip-smoke"
              style={{ marginTop: 12, marginBottom: 0 }}
              data-testid="payslip-total-mismatch"
            >
              <strong>Internal check failed.</strong> The deduction lines total{" "}
              {money(deductionTotal)} but gross minus net is {money(impliedTotal)}.
              One of the two is wrong; do not rely on this payslip until the
              difference is explained.
            </div>
          )}
          <div className="payslip-note">
            Taxable income {money(payslip.taxable_income)}
            {sumStrings([preTaxTotal]) !== "0.00"
              ? ` after ${money(preTaxTotal)} of pre-tax deductions`
              : ""}
            .
          </div>
        </div>

        <div className="payslip-net">
          <span className="payslip-net-label">Net pay</span>
          <span className="payslip-net-value" data-testid="payslip-net">
            {money(payslip.net)}
          </span>
        </div>

        <div className="payslip-section">
          <div className="payslip-section-title">
            Employer contributions — not deducted from net pay
          </div>
          <table className="payslip-table">
            <thead>
              <tr>
                <th>Description</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>UIF (employer)</td>
                <td className="num">{money(payslip.uif_employer)}</td>
              </tr>
              <tr>
                <td>SDL</td>
                <td className="num">{money(payslip.sdl)}</td>
              </tr>
              {g.employer
                .filter((l) => !l.label.startsWith("UIF (employer)") && l.label !== "SDL")
                .map((l) => (
                  <tr key={l.id}>
                    <td>{l.label}</td>
                    <td className="num">{money(l.amount)}</td>
                  </tr>
                ))}
            </tbody>
          </table>

          <div className="payslip-ctc">
            <span className="payslip-ctc-label">Cost to company</span>
            <span className="payslip-ctc-value" data-testid="payslip-ctc">
              {money(ctc)}
            </span>
          </div>
          <div className="payslip-note">
            What the employer pays: gross {money(payslip.gross)}, plus employer
            UIF {money(payslip.uif_employer)}, SDL {money(payslip.sdl)}
            {employerOther !== "0.00"
              ? `, and employer contributions of ${money(employerOther)}`
              : ""}
            . Net pay, above, is what the employee receives.
          </div>
        </div>

        <div className="payslip-foot">
          Computed {longDate(payslip.computed_at.slice(0, 10))} · revision{" "}
          {payslip.revision} · status {payslip.status}
          {data.calculation_context["tax_method"] !== undefined && (
            <> · tax method {String(data.calculation_context["tax_method"])}</>
          )}
          {data.calculation_context["source_version"] !== undefined && (
            <> · tables {String(data.calculation_context["source_version"])}</>
          )}
          <br />
          This document is generated from recorded attendance, approved pay rates
          and the statutory tables in force on the pay date. Amounts are
          calculated to the cent and are not rounded for presentation. Retain for
          your records.
        </div>
      </div>

      <div className="no-print">
        <Group justify="center" mt="lg" gap="sm">
          <Button
            variant="light"
            loading={downloading}
            onClick={onDownload}
            data-testid="payslip-download"
          >
            Download PDF
          </Button>
          <Badge color={statusColor(payslip.status)} variant="light">
            {payslip.status}
          </Badge>
          <Text size="xs" c="dimmed">
            Ctrl+P prints this page as A4
          </Text>
        </Group>
      </div>

      <Stack gap={0} />
    </div>
  );
}