import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Badge,
  Card,
  Center,
  Container,
  Divider,
  Group,
  Loader,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import {
  ReportsApiError,
  fetchDeductions,
  fetchEmployeeEarnings,
  fetchReconciliation,
  fetchStatutory,
  fetchSummary,
  listPayPeriods,
  type DeductionBreakdownRow,
  type EmployeeEarningsRow,
  type PayPeriod,
  type PayrollSummary,
  type Reconciliation,
  type StatutoryLiability,
} from "../../api/payrollReports";
import { colors } from "../../theme/colors";

/**
 * Payroll reports and reconciliation (M8).
 *
 * Every figure comes from persisted payslips via the backend. This page renders
 * them and never recalculates: a report that recomputes can disagree with the
 * payslip it describes, and then two numbers exist for the same money.
 *
 * Employee deductions and employer cost appear in separate sections. They are
 * different amounts -- employer UIF and SDL are never withheld from an employee
 * -- and combining them would overstate take-home pay.
 */

function money(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return n.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function StatCard({
  label,
  value,
  sub,
  testId,
}: {
  label: string;
  value: string;
  sub?: string;
  testId?: string;
}) {
  return (
    <Card withBorder data-testid={testId}>
      <Stack gap={2}>
        <Text size="xs" c="dimmed">
          {label}
        </Text>
        <Text size="lg" fw={600}>
          {value}
        </Text>
        {sub && (
          <Text size="xs" c="dimmed">
            {sub}
          </Text>
        )}
      </Stack>
    </Card>
  );
}

export function PayrollReportsPage() {
  const [periods, setPeriods] = useState<PayPeriod[]>([]);
  const [periodId, setPeriodId] = useState<string | null>(null);
  const [loadingPeriods, setLoadingPeriods] = useState(true);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [summary, setSummary] = useState<PayrollSummary | null>(null);
  const [employees, setEmployees] = useState<EmployeeEarningsRow[]>([]);
  const [deductions, setDeductions] = useState<DeductionBreakdownRow[]>([]);
  const [statutory, setStatutory] = useState<StatutoryLiability | null>(null);
  const [recon, setRecon] = useState<Reconciliation | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const list = await listPayPeriods();
        setPeriods(list);
        if (list.length > 0) setPeriodId(list[0].id);
      } catch (e) {
        setErrorMsg(
          e instanceof ReportsApiError
            ? e.message
            : "Could not load pay periods.",
        );
      } finally {
        setLoadingPeriods(false);
      }
    })();
  }, []);

  const load = useCallback(async (id: string) => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [s, e, d, st, rc] = await Promise.all([
        fetchSummary(id),
        fetchEmployeeEarnings(id),
        fetchDeductions(id),
        fetchStatutory(id),
        fetchReconciliation(id),
      ]);
      setSummary(s);
      setEmployees(e);
      setDeductions(d);
      setStatutory(st);
      setRecon(rc);
    } catch (err) {
      setErrorMsg(
        err instanceof ReportsApiError
          ? err.message
          : "Could not load reports.",
      );
      setSummary(null);
      setEmployees([]);
      setDeductions([]);
      setStatutory(null);
      setRecon(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (periodId) void load(periodId);
  }, [periodId, load]);

  if (loadingPeriods) {
    return (
      <Center h="50vh">
        <Loader />
      </Center>
    );
  }

  const periodOptions = periods.map((p) => ({
    value: p.id,
    label: `${p.period_key} (${p.start_date} → ${p.end_date}) · ${p.status}`,
  }));

  return (
    <Container size="xl" py="xl">
      <Stack>
        <div>
          <Title order={2}>Payroll reports</Title>
          <Text size="sm" c="dimmed">
            Read from persisted payslips. Nothing here recalculates.
          </Text>
        </div>

        {errorMsg && (
          <Alert color={colors.problem} data-testid="reports-error">
            {errorMsg}
          </Alert>
        )}

        {periods.length === 0 ? (
          <Alert color={colors.pending} data-testid="reports-no-periods">
            No pay periods exist yet. Create one under Pay periods before running
            payroll.
          </Alert>
        ) : (
          <Select
            label="Pay period"
            data={periodOptions}
            value={periodId}
            onChange={setPeriodId}
            searchable
            allowDeselect={false}
            style={{ maxWidth: 480 }}
            data-testid="reports-period"
          />
        )}

        {loading && <Loader size="sm" />}

        {summary && (
          <Stack>
            <SimpleGrid cols={{ base: 2, md: 4 }} data-testid="reports-summary">
              <StatCard
                label="Headcount"
                value={String(summary.headcount)}
                sub="payslips counted"
                testId="report-headcount"
              />
              <StatCard
                label="Gross"
                value={money(summary.gross)}
                testId="report-gross"
              />
              <StatCard
                label="Net pay"
                value={money(summary.net)}
                sub="what employees receive"
                testId="report-net"
              />
              <StatCard
                label="Employer total cost"
                value={money(summary.employer_total_cost)}
                sub="gross + employer UIF + SDL"
                testId="report-employer-cost"
              />
            </SimpleGrid>

            {summary.headcount > 0 && (
              <Alert
                color={colors.approved}
                variant="light"
                data-testid="reports-cost-note"
              >
                Net pay ({money(summary.net)}) and employer cost (
                {money(summary.employer_total_cost)}) are different amounts. They
                differ by the employer&apos;s own UIF and SDL contributions, which
                are never deducted from an employee.
              </Alert>
            )}

            <Tabs defaultValue="summary">
              <Tabs.List>
                <Tabs.Tab value="summary">Summary</Tabs.Tab>
                <Tabs.Tab value="employees">Employees</Tabs.Tab>
                <Tabs.Tab value="deductions">Deductions</Tabs.Tab>
                <Tabs.Tab value="statutory">Statutory</Tabs.Tab>
                <Tabs.Tab
                  value="reconciliation"
                  data-testid="tab-reconciliation"
                >
                  Reconciliation
                  {recon && !recon.all_ok && (
                    <Badge size="xs" color={colors.problem} ml={6}>
                      {recon.checks.filter((c) => !c.ok).length}
                    </Badge>
                  )}
                </Tabs.Tab>
              </Tabs.List>

              <Tabs.Panel value="summary" pt="md">
                <Card withBorder data-testid="panel-summary">
                  <Table>
                    <Table.Tbody>
                      {(
                        [
                          ["Gross", summary.gross],
                          ["Pre-tax deductions", summary.pre_tax_deductions],
                          ["Taxable income", summary.taxable_income],
                          ["PAYE", summary.paye],
                          ["UIF (employee)", summary.uif_employee],
                          ["Other deductions", summary.other_deductions],
                          ["Reimbursements", summary.reimbursements],
                          ["Net pay", summary.net],
                        ] as [string, string][]
                      ).map(([label, value]) => (
                        <Table.Tr key={label}>
                          <Table.Td>{label}</Table.Td>
                          <Table.Td style={{ textAlign: "right" }}>
                            {money(value)}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                      <Table.Tr>
                        <Table.Td colSpan={2}>
                          <Divider my={4} />
                        </Table.Td>
                      </Table.Tr>
                      {(
                        [
                          ["UIF (employer)", summary.uif_employer],
                          ["SDL", summary.sdl],
                          ["Other employer costs", summary.employer_other_costs],
                          ["Employer total cost", summary.employer_total_cost],
                        ] as [string, string][]
                      ).map(([label, value]) => (
                        <Table.Tr key={label}>
                          <Table.Td>
                            <Text fw={600}>{label}</Text>
                          </Table.Td>
                          <Table.Td style={{ textAlign: "right" }}>
                            <Text fw={600}>{money(value)}</Text>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Card>
              </Tabs.Panel>

              <Tabs.Panel value="employees" pt="md">
                <Card withBorder data-testid="panel-employees">
                  {employees.length === 0 ? (
                    <Text size="sm" c="dimmed">
                      No payslips in this period.
                    </Text>
                  ) : (
                    <Table striped highlightOnHover>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Code</Table.Th>
                          <Table.Th>Name</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>Gross</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>PAYE</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>
                            UIF (emp)
                          </Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>Other</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>Net</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>
                            Employer cost
                          </Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {employees.map((r) => (
                          <Table.Tr key={r.employee_id}>
                            <Table.Td>{r.employee_code}</Table.Td>
                            <Table.Td>{r.employee_name}</Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.gross)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.paye)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.uif_employee)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.other_deductions)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.net)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(r.employer_total_cost)}
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  )}
                </Card>
              </Tabs.Panel>

              <Tabs.Panel value="deductions" pt="md">
                <Card withBorder data-testid="panel-deductions">
                  {deductions.length === 0 ? (
                    <Text size="sm" c="dimmed">
                      No deduction lines in this period.
                    </Text>
                  ) : (
                    <Table>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Step</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>Total</Table.Th>
                          <Table.Th style={{ textAlign: "right" }}>
                            Employees
                          </Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {deductions.map((d) => (
                          <Table.Tr key={d.code}>
                            <Table.Td>{d.label}</Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(d.total)}
                            </Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {d.employee_count}
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  )}
                  <Text size="xs" c="dimmed" mt="sm">
                    Employer contributions are excluded: they are not deducted
                    from an employee and appear under Summary and Statutory.
                  </Text>
                </Card>
              </Tabs.Panel>

              <Tabs.Panel value="statutory" pt="md">
                <Card withBorder data-testid="panel-statutory">
                  {statutory ? (
                    <Table>
                      <Table.Tbody>
                        {(
                          [
                            ["PAYE", statutory.paye],
                            ["UIF employee", statutory.uif_employee],
                            ["UIF employer", statutory.uif_employer],
                            ["UIF total", statutory.uif_total],
                            ["SDL", statutory.sdl],
                          ] as [string, string][]
                        ).map(([label, value]) => (
                          <Table.Tr key={label}>
                            <Table.Td>{label}</Table.Td>
                            <Table.Td style={{ textAlign: "right" }}>
                              {money(value)}
                            </Table.Td>
                          </Table.Tr>
                        ))}
                        <Table.Tr>
                          <Table.Td>
                            <Text fw={600}>Total liability</Text>
                          </Table.Td>
                          <Table.Td style={{ textAlign: "right" }}>
                            <Text fw={600}>
                              {money(statutory.total_liability)}
                            </Text>
                          </Table.Td>
                        </Table.Tr>
                      </Table.Tbody>
                    </Table>
                  ) : (
                    <Text size="sm" c="dimmed">
                      No statutory figures for this period.
                    </Text>
                  )}
                </Card>
              </Tabs.Panel>

              <Tabs.Panel value="reconciliation" pt="md">
                <Card withBorder data-testid="panel-reconciliation">
                  {!recon ? (
                    <Text size="sm" c="dimmed">
                      Nothing to reconcile.
                    </Text>
                  ) : (
                    <Stack>
                      <Group justify="space-between">
                        <Text size="sm" c="dimmed">
                          {recon.payslip_count} current payslip
                          {recon.payslip_count === 1 ? "" : "s"} checked
                        </Text>
                        <Badge
                          color={recon.all_ok ? colors.approved : colors.problem}
                          data-testid="reconciliation-status"
                        >
                          {recon.all_ok ? "all checks pass" : "discrepancies"}
                        </Badge>
                      </Group>

                      <Table data-testid="reconciliation-checks">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Check</Table.Th>
                            <Table.Th style={{ textAlign: "right" }}>
                              Payslip
                            </Table.Th>
                            <Table.Th style={{ textAlign: "right" }}>
                              Lines / expected
                            </Table.Th>
                            <Table.Th style={{ textAlign: "right" }}>
                              Difference
                            </Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {recon.checks.map((c) => (
                            <Table.Tr key={c.name}>
                              <Table.Td>
                                <Stack gap={0}>
                                  <Text size="sm">{c.name}</Text>
                                  <Text size="xs" c="dimmed">
                                    {c.description}
                                  </Text>
                                </Stack>
                              </Table.Td>
                              <Table.Td style={{ textAlign: "right" }}>
                                {money(c.left)}
                              </Table.Td>
                              <Table.Td style={{ textAlign: "right" }}>
                                {money(c.right)}
                              </Table.Td>
                              <Table.Td style={{ textAlign: "right" }}>
                                <Badge
                                  color={c.ok ? colors.approved : colors.problem}
                                >
                                  {money(c.difference)}
                                </Badge>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>

                      {recon.warnings.length > 0 && (
                        <Alert
                          color={colors.pending}
                          data-testid="reconciliation-warnings"
                        >
                          <Stack gap={4}>
                            {recon.warnings.map((w) => (
                              <Text key={w} size="xs">
                                {w}
                              </Text>
                            ))}
                          </Stack>
                        </Alert>
                      )}

                      <Text size="xs" c="dimmed">
                        A difference is reported, never hidden or corrected. A
                        non-zero difference means the payslip columns and their
                        line detail disagree; the figure a payslip was paid from
                        is the one to trust.
                      </Text>
                    </Stack>
                  )}
                </Card>
              </Tabs.Panel>
            </Tabs>
          </Stack>
        )}
      </Stack>
    </Container>
  );
}