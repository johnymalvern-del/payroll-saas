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
  Group,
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
 * Employee profile with a Biometrics tab.
 *
 * Spec section 1 asks for biometrics *inside* the employee profile rather than
 * inside employee registration. Registration is HR data; biometrics is special
 * personal information with its own consent, retention and access rules. Putting
 * enrolment in the registration form would also make declining biometrics a
 * condition of being registered, which policy section 4 forbids.
 *
 * The biometrics tab has its own space so all seven data points from section 2
 * fit: both modalities, enrolment date, consent, provider, last verification and
 * history.
 */
function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString();
  } catch {
    return iso;
  }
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
    <Container size="md" py="xl">
      <Stack>
        <Anchor size="sm" onClick={() => navigate("/employees")}>
          ← Back to employees
        </Anchor>

        <Group justify="space-between" align="flex-start">
          <div>
            <Title order={2} data-testid="employee-detail-name">
              {employee.first_name} {employee.last_name}
            </Title>
            <Text size="sm" c="dimmed" data-testid="employee-detail-code">
              {employee.employee_code}
            </Text>
          </div>
          <Badge color={employee.status === "active" ? colors.approved : "gray"}>
            {employee.status}
          </Badge>
        </Group>

        <Tabs defaultValue="profile">
          <Tabs.List>
            <Tabs.Tab value="profile">Profile</Tabs.Tab>
            <Tabs.Tab value="biometrics" data-testid="tab-biometrics">
              Biometrics
            </Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="profile" pt="md">
            <Card withBorder>
              <Grid>
                <Grid.Col span={6}>
                  <Field label="Employee code" value={employee.employee_code} />
                </Grid.Col>
                <Grid.Col span={6}>
                  <Field label="Status" value={employee.status} />
                </Grid.Col>
                <Grid.Col span={6}>
                  <Field label="Type" value={employee.employee_type ?? "—"} />
                </Grid.Col>
                <Grid.Col span={6}>
                  <Field label="Pay basis" value={employee.pay_basis ?? "—"} />
                </Grid.Col>
                <Grid.Col span={6}>
                  <Field label="Hired" value={fmtDate(employee.hire_date)} />
                </Grid.Col>
                <Grid.Col span={6}>
                  <Field
                    label="Terminated"
                    value={fmtDate(employee.termination_date ?? null)}
                  />
                </Grid.Col>
              </Grid>
            </Card>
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