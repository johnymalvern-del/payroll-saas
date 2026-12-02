import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Alert,
  Anchor,
  Badge,
  Card,
  Center,
  Container,
  Grid,
  Loader,
  Stack,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import { fetchEmployee, type EmployeeOut } from "../api/employees";
import { BiometricPanel } from "../components/BiometricPanel";
import { colors } from "../theme/colors";

/**
 * Employee profile with the seven sections section 3A asks for.
 *
 * Biometrics is one tab among six, not a page of its own: enrolment is HR data
 * collection with its own consent and retention rules, and section 3A requires
 * exactly one location for it. Putting it beside the other employee facts is
 * what makes that true.
 */
function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString();
  } catch {
    return iso;
  }
}

function money(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <Stack gap={0}>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="sm">{value}</Text>
    </Stack>
  );
}

function PersonalTab({ e }: { e: EmployeeOut }) {
  return (
    <Card withBorder data-testid="tab-panel-personal">
      <Grid>
        <Grid.Col span={6}>
          <Field label="First name" value={e.first_name} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Last name" value={e.last_name} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="ID number" value={e.national_id_masked ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Date of birth" value={fmtDate(e.date_of_birth)} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Email" value={e.email ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Mobile" value={e.mobile ?? "—"} />
        </Grid.Col>
        <Grid.Col span={12}>
          <Field label="Notes" value={e.notes ?? "—"} />
        </Grid.Col>
      </Grid>
    </Card>
  );
}

function EmploymentTab({ e }: { e: EmployeeOut }) {
  return (
    <Card withBorder data-testid="tab-panel-employment">
      <Grid>
        <Grid.Col span={6}>
          <Field label="Employee code" value={e.employee_code} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field
            label="Status"
            value={
              <Badge color={e.status === "active" ? colors.approved : "gray"}>
                {e.status}
              </Badge>
            }
          />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Job title" value={e.job_title ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Type" value={e.employee_type} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Hired" value={fmtDate(e.hire_date)} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Terminated" value={fmtDate(e.termination_date)} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Clocks attendance" value={e.clocks ? "Yes" : "No"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Overtime eligible" value={e.overtime_eligible ? "Yes" : "No"} />
        </Grid.Col>
      </Grid>
    </Card>
  );
}

function SalaryTab({ e }: { e: EmployeeOut }) {
  return (
    <Card withBorder data-testid="tab-panel-salary">
      <Grid>
        <Grid.Col span={6}>
          <Field label="Pay basis" value={e.pay_basis} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Pay frequency" value={e.pay_frequency} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Base rate" value={money(e.base_rate)} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="UIF exempt" value={e.uif_exempt ? "Yes" : "No"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Tax number" value={e.tax_number ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field
            label="Medical dependants"
            value={String(e.medical_aid_dependants)}
          />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Bank" value={e.bank_name ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field
            label="Account"
            value={e.bank_account_number_masked ?? "—"}
          />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Branch code" value={e.bank_branch_code ?? "—"} />
        </Grid.Col>
        <Grid.Col span={6}>
          <Field label="Account type" value={e.account_type ?? "—"} />
        </Grid.Col>
      </Grid>
    </Card>
  );
}

function AttendanceTab({ e }: { e: EmployeeOut }) {
  const navigate = useNavigate();
  return (
    <Card withBorder data-testid="tab-panel-attendance">
      <Stack>
        <Text size="sm">
          Attendance is calculated by the attendance engine from clock-in and
          clock-out punches, and shown on the attendance sheet for a date range.
        </Text>
        <Anchor size="sm" onClick={() => navigate("/attendance")}>
          Open the attendance sheet →
        </Anchor>
        <Text size="xs" c="dimmed">
          Punches attributed to {e.employee_code} appear there. Exceptions raised
          during computation are under Attendance → Exceptions.
        </Text>
      </Stack>
    </Card>
  );
}

function LeaveTab({ e }: { e: EmployeeOut }) {
  const navigate = useNavigate();
  return (
    <Card withBorder data-testid="tab-panel-leave">
      <Stack>
        <Text size="sm">
          Leave requests and balances for {e.first_name} {e.last_name} are managed
          on the leave screens, where a request can be raised, approved and
          tracked through its approval chain.
        </Text>
        <Anchor size="sm" onClick={() => navigate("/leave/admin")}>
          Open leave administration →
        </Anchor>
        <Anchor size="sm" onClick={() => navigate("/leave/calendar")}>
          Open the leave calendar →
        </Anchor>
      </Stack>
    </Card>
  );
}

function DocumentsTab() {
  return (
    <Card withBorder data-testid="tab-panel-documents">
      <Alert color={colors.pending}>
        Document storage is not implemented. There is no endpoint for uploading or
        retrieving employee documents, and no retention rule for them, so nothing
        is shown here rather than a placeholder that implies files exist.
      </Alert>
    </Card>
  );
}

export function EmployeeDetailPage() {
  const { employeeId } = useParams<{ employeeId: string }>();
  const navigate = useNavigate();
  const [employee, setEmployee] = useState<EmployeeOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!employeeId) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      setEmployee(await fetchEmployee(employeeId));
    } catch (e) {
      setErrorMsg((e as Error).message || "Could not load this employee.");
    } finally {
      setLoading(false);
    }
  }, [employeeId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <Center h="50vh">
        <Loader />
      </Center>
    );
  }

  if (errorMsg || !employee) {
    return (
      <Container size="md" py="xl">
        <Alert color={colors.problem} data-testid="employee-detail-error">
          {errorMsg ?? "Employee not found."}
        </Alert>
      </Container>
    );
  }

  return (
    <Container size="lg" py="xl">
      <Stack>
        <Anchor size="sm" onClick={() => navigate("/employees")}>
          ← Back to employees
        </Anchor>

        <div>
          <Title order={2} data-testid="employee-detail-name">
            {employee.first_name} {employee.last_name}
          </Title>
          <Text size="sm" c="dimmed" data-testid="employee-detail-code">
            {employee.employee_code}
          </Text>
        </div>

        <Tabs defaultValue="personal" keepMounted={false}>
          <Tabs.List>
            <Tabs.Tab value="personal">Personal</Tabs.Tab>
            <Tabs.Tab value="employment">Employment</Tabs.Tab>
            <Tabs.Tab value="salary">Salary</Tabs.Tab>
            <Tabs.Tab value="attendance">Attendance</Tabs.Tab>
            <Tabs.Tab value="leave">Leave</Tabs.Tab>
            <Tabs.Tab value="documents">Documents</Tabs.Tab>
            <Tabs.Tab value="biometrics" data-testid="tab-biometrics">
              Biometrics
            </Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="personal" pt="md">
            <PersonalTab e={employee} />
          </Tabs.Panel>
          <Tabs.Panel value="employment" pt="md">
            <EmploymentTab e={employee} />
          </Tabs.Panel>
          <Tabs.Panel value="salary" pt="md">
            <SalaryTab e={employee} />
          </Tabs.Panel>
          <Tabs.Panel value="attendance" pt="md">
            <AttendanceTab e={employee} />
          </Tabs.Panel>
          <Tabs.Panel value="leave" pt="md">
            <LeaveTab e={employee} />
          </Tabs.Panel>
          <Tabs.Panel value="documents" pt="md">
            <DocumentsTab />
          </Tabs.Panel>
          <Tabs.Panel value="biometrics" pt="md">
            <BiometricPanel
              employeeId={employee.id}
              employeeLabel={`${employee.first_name} ${employee.last_name} (${employee.employee_code})`}
              onChanged={() => void load()}
            />
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </Container>
  );
}