import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Alert,
  Badge,
  Button,
  Card,
  Center,
  Group,
  Loader,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import {
  PayslipApiError,
  listPayslips,
  type PayslipOut,
} from "../../api/payslips";

function money(value: string): string {
  const negative = value.startsWith("-");
  const body = negative ? value.slice(1) : value;
  const [whole, frac = "00"] = body.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return `${negative ? "-" : ""}R ${grouped}.${frac.padEnd(2, "0").slice(0, 2)}`;
}

function statusColor(status: string): string {
  if (status === "current") return "approved";
  if (status === "preview") return "pending";
  if (status === "superseded") return "gray";
  return "gray";
}

/**
 * Payslip register.
 *
 * Lists status='current' by default, which is what the API returns when no
 * status is supplied. A payslip only exists here once a payroll run has
 * persisted it; an empty list means no run has completed, not that the screen
 * is broken.
 */
export function PayslipsPage(): React.ReactElement {
  const [items, setItems] = useState<PayslipOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listPayslips()
      .then((res) => {
        if (!cancelled) setItems(res.items);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(
          e instanceof PayslipApiError
            ? e.message
            : e instanceof Error
              ? e.message
              : "Could not load payslips",
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (loading) {
    return (
      <Center mih={200}>
        <Loader data-testid="payslips-loading" />
      </Center>
    );
  }

  return (
    <Stack gap="md">
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={3}>Payslips</Title>
          <Text size="sm" c="dimmed">
            Every payslip produced by a completed payroll run, most recent first.
          </Text>
        </div>
        <Badge variant="light">{items.length} payslip(s)</Badge>
      </Group>

      {error !== null && (
        <Alert color="problem" title="Could not load payslips">
          {error}
        </Alert>
      )}

      <Card withBorder data-testid="payslip-list">
        {items.length === 0 ? (
          <Stack gap="xs" align="center" py="xl">
            <Text fw={600}>No payslips yet</Text>
            <Text size="sm" c="dimmed" ta="center" maw={520}>
              A payslip appears here once a payroll run has calculated and stored
              one. Run a preview or finalise a pay period in Pay periods.
            </Text>
            <Button component={Link} to="/payroll/pay-periods" variant="light" mt="xs">
              Go to pay periods
            </Button>
          </Stack>
        ) : (
          <Table highlightOnHover striped>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Employee</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th style={{ textAlign: "right" }}>Gross</Table.Th>
                <Table.Th style={{ textAlign: "right" }}>PAYE</Table.Th>
                <Table.Th style={{ textAlign: "right" }}>UIF</Table.Th>
                <Table.Th style={{ textAlign: "right" }}>Net</Table.Th>
                <Table.Th style={{ textAlign: "right" }}>Rev</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {items.map((p) => (
                <Table.Tr key={p.id}>
                  <Table.Td>
                    <Text size="sm" ff="monospace">
                      {p.employee_id.slice(0, 8)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Badge size="xs" color={statusColor(p.status)} variant="light">
                      {p.status}
                    </Badge>
                  </Table.Td>
                  <Table.Td style={{ textAlign: "right" }}>{money(p.gross)}</Table.Td>
                  <Table.Td style={{ textAlign: "right" }}>{money(p.paye)}</Table.Td>
                  <Table.Td style={{ textAlign: "right" }}>{money(p.uif_employee)}</Table.Td>
                  <Table.Td style={{ textAlign: "right" }}>
                    <Text fw={600} size="sm">
                      {money(p.net)}
                    </Text>
                  </Table.Td>
                  <Table.Td style={{ textAlign: "right" }}>{p.revision}</Table.Td>
                  <Table.Td>
                    <Button
                      component={Link}
                      to={`/payroll/payslips/${p.id}`}
                      size="xs"
                      variant="subtle"
                    >
                      View
                    </Button>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Card>
    </Stack>
  );
}