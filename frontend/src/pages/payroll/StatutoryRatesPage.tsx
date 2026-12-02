import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  Center,
  Container,
  Divider,
  Group,
  Loader,
  Modal,
  Select,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import {
  StatutoryApiError,
  applyStatutoryDocument,
  fetchCoverage,
  endDateStatutoryTable,
  getStatutoryTable,
  listStatutoryTables,
  validateStatutoryDocument,
  type StatutoryCoverage,
  type StatutoryTable,
  type StatutoryTableDetail,
  type ValidateResult,
} from "../../api/statutory";
import { colors } from "../../theme/colors";

/**
 * Statutory rate management.
 *
 * Rates are not in source code. They arrive as versioned, effective-dated tables
 * loaded through this screen, and every version is kept so a payroll run for an
 * old tax year recalculates against the table that was in force then.
 *
 * The workflow is deliberately two-step. Validate returns the loader's errors
 * and the diff against the active table without writing anything; Apply requires
 * the administrator to type the version string. A payroll run cannot be undone
 * silently, so neither can the rates it reads.
 */
const TABLE_TYPES = [
  { value: "tax_bracket", label: "Tax brackets (PAYE)" },
  { value: "tax_rebate", label: "Tax rebates" },
  { value: "tax_threshold", label: "Tax thresholds" },
  { value: "medical_credit", label: "Medical tax credits" },
  { value: "retirement_limit", label: "Retirement contribution limit" },
  { value: "uif", label: "UIF" },
  { value: "sdl", label: "SDL" },
];

const TYPE_LABEL: Record<string, string> = Object.fromEntries(
  TABLE_TYPES.map((t) => [t.value, t.label]),
);

/**
 * A minimal skeleton for a first-ever load.
 *
 * Only tax_bracket is filled in, because its fields are the ones the loader
 * validates by name (lower_bound, upper_bound, rate, base_tax) and a wrong
 * skeleton would produce confusing errors. Every figure is a placeholder that
 * the server will reject until replaced -- deliberately, so nobody ships "1".
 */
function skeletonFor(tableType: string): Record<string, unknown> {
  // Empty metadata on purpose: validate_document requires every one of these to
  // be truthy, so a skeleton cannot be applied until real values are supplied.
  const base = {
    country_code: "ZA",
    table_type: tableType,
    version: "",
    tax_year: "",
    source_document: "",
    source_url: "https://www.sars.gov.za/",
    source_date: "",
    effective_from: "",
    effective_to: "",
    rows: [] as Record<string, unknown>[],
  };

  // One row per required row_key. The loader compares the SET of row_key values
  // against REQUIRED_ROW_KEYS (statutory_loader.py:229), so folding several
  // figures into one row would be rejected as missing keys.
  // Every numeric figure must be under `amount`. payroll_tax._value_of and
  // payroll_uif_sdl._value_of read row["amount"] then row["value"] and raise
  // STATUTORY_TABLE_INVALID otherwise -- they do not read "rate".
  const row = (key: string, extra: Record<string, unknown> = {}) => ({
    row_key: key,
    ...extra,
  });

  switch (tableType) {
    case "tax_bracket":
      // One bracket covering everything at 0%. Replace every figure from the
      // published SARS table; the loader checks contiguity, first bracket
      // starting at 0, last bracket having no upper bound, and rate in [0, 1].
      base.rows = [
        { row_key: "b1", lower_bound: 0, upper_bound: null, rate: 0, base_tax: 0 },
      ];
      break;
    case "tax_rebate":
      base.rows = [
        row("primary", { amount: 0 }),
        row("secondary_65", { amount: 0 }),
        row("tertiary_75", { amount: 0 }),
      ];
      break;
    case "tax_threshold":
      base.rows = [
        row("below_age_65", { amount: 0 }),
        row("age_65_to_74", { amount: 0 }),
        row("age_75_plus", { amount: 0 }),
      ];
      break;
    case "medical_credit":
      base.rows = [
        row("first_member", { amount: 0 }),
        row("additional_member", { amount: 0 }),
        row("first_dependant", { amount: 0 }),
      ];
      break;
    case "uif":
      base.rows = [
        row("employee_rate", { amount: 0 }),
        row("employer_rate", { amount: 0 }),
        row("monthly_ceiling", { amount: 0 }),
      ];
      break;
    case "sdl":
      base.rows = [
        row("rate", { amount: 0 }),
        row("exemption_threshold_annual", { amount: 0 }),
      ];
      break;
    case "retirement_limit":
      base.rows = [
        row("percentage_of_taxable_income", { amount: 0 }),
        row("annual_cap", { amount: 0 }),
      ];
      break;
    default:
      base.rows = [row("default", { amount: 0 })];
  }
  return base;
}

function fmtDate(v: string | null): string {
  if (!v) return "—";
  return v;
}

export function StatutoryRatesPage() {
  const [tables, setTables] = useState<StatutoryTable[]>([]);
  const [coverage, setCoverage] = useState<StatutoryCoverage | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const [detail, setDetail] = useState<StatutoryTableDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [editorOpen, setEditorOpen] = useState(false);
  const [editorType, setEditorType] = useState("tax_bracket");
  const [editorJson, setEditorJson] = useState("");
  const [validation, setValidation] = useState<ValidateResult | null>(null);
  const [typedVersion, setTypedVersion] = useState("");
  const [busy, setBusy] = useState(false);

  const [endDateTarget, setEndDateTarget] = useState<StatutoryTable | null>(null);
  const [endDateValue, setEndDateValue] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [list, cov] = await Promise.all([
        listStatutoryTables(),
        fetchCoverage().catch(() => null),
      ]);
      setTables(list);
      setCoverage(cov);
    } catch (e) {
      setErrorMsg(
        e instanceof StatutoryApiError ? e.message : "Could not load rate tables.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const grouped = useMemo(() => {
    const m = new Map<string, StatutoryTable[]>();
    for (const t of tables) {
      const list = m.get(t.table_type) ?? [];
      list.push(t);
      m.set(t.table_type, list);
    }
    return m;
  }, [tables]);

  const openDetail = async (id: string) => {
    setDetailLoading(true);
    setErrorMsg(null);
    try {
      setDetail(await getStatutoryTable(id));
    } catch (e) {
      setErrorMsg(
        e instanceof StatutoryApiError ? e.message : "Could not load the table.",
      );
    } finally {
      setDetailLoading(false);
    }
  };

  const openEditor = async (tableType: string) => {
    setEditorType(tableType);
    setValidation(null);
    setTypedVersion("");
    setErrorMsg(null);
    setInfoMsg(null);

    const active = (grouped.get(tableType) ?? []).find((t) => t.is_active);
    if (active) {
      // Prefill from the active version so only the changed figures need typing.
      try {
        const d = await getStatutoryTable(active.id);
        const doc = {
          country_code: d.country_code,
          table_type: d.table_type,
          version: "",
          tax_year: d.tax_year ?? "",
          source_document: d.source_document ?? "",
          source_url: d.source_url ?? "",
          source_date: "",
          effective_from: "",
          effective_to: "",
          rows: d.rows.map((r) => ({ row_key: r.row_key, ...r.row_data })),
        };
        setEditorJson(JSON.stringify(doc, null, 2));
      } catch {
        setEditorJson(JSON.stringify(skeletonFor(tableType), null, 2));
      }
    } else {
      setEditorJson(JSON.stringify(skeletonFor(tableType), null, 2));
    }
    setEditorOpen(true);
  };

  const parseEditor = (): Record<string, unknown> | null => {
    try {
      return JSON.parse(editorJson) as Record<string, unknown>;
    } catch (e) {
      setErrorMsg(`The document is not valid JSON: ${(e as Error).message}`);
      return null;
    }
  };

  const doValidate = async () => {
    const doc = parseEditor();
    if (!doc) return;
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const result = await validateStatutoryDocument(doc);
      setValidation(result);
      if (result.ok) {
        setInfoMsg("Valid. Review the differences, then type the version to apply.");
      }
    } catch (e) {
      setErrorMsg(
        e instanceof StatutoryApiError ? e.message : "Validation failed.",
      );
      setValidation(null);
    } finally {
      setBusy(false);
    }
  };

  const doApply = async () => {
    const doc = parseEditor();
    if (!doc) return;
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const result = await applyStatutoryDocument(doc, typedVersion);
      setEditorOpen(false);
      setValidation(null);
      setInfoMsg(
        `Loaded ${TYPE_LABEL[result.table_type] ?? result.table_type} version ${result.version}, effective ${result.effective_from} to ${result.effective_to}.`,
      );
      await load();
    } catch (e) {
      setErrorMsg(
        e instanceof StatutoryApiError
          ? `${e.message}${e.status === 409 ? " End-date the active version first." : ""}`
          : "Could not apply the table.",
      );
    } finally {
      setBusy(false);
    }
  };

  const doEndDate = async () => {
    if (!endDateTarget) return;
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const updated = await endDateStatutoryTable(endDateTarget.id, endDateValue);
      setEndDateTarget(null);
      setInfoMsg(
        `Version ${updated.version} now ends ${updated.effective_to}. Its figures are unchanged and still apply to payroll before that date.`,
      );
      await load();
    } catch (e) {
      setErrorMsg(
        e instanceof StatutoryApiError ? e.message : "Could not end-date the table.",
      );
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <Center h="50vh">
        <Loader />
      </Center>
    );
  }

  const editorDoc = (() => {
    try {
      return JSON.parse(editorJson) as Record<string, unknown>;
    } catch {
      return null;
    }
  })();

  return (
    <Container size="lg" py="xl">
      <Stack>
        <div>
          <Title order={2}>Statutory rates</Title>
          <Text size="sm" c="dimmed">
            Country ZA. Rates are versioned and effective-dated; every version is
            kept so historical payroll recalculates against the table in force at
            the time.
          </Text>
        </div>

        {errorMsg && (
          <Alert color={colors.problem} data-testid="statutory-error">
            {errorMsg}
          </Alert>
        )}
        {infoMsg && (
          <Alert color={colors.approved} data-testid="statutory-info">
            {infoMsg}
          </Alert>
        )}

        {tables.length === 0 && (
          <Alert color={colors.pending} data-testid="statutory-empty">
            No statutory tables are loaded. Payroll cannot run until at least the
            tax brackets, rebates, thresholds, UIF and SDL tables exist for the
            period being paid. Use <b>Load version</b> below for each type.
          </Alert>
        )}

        {coverage && (
          <Card withBorder data-testid="coverage-panel">
            <Stack gap="sm">
              <Group justify="space-between">
                <div>
                  <Title order={4}>Coverage for {coverage.on_date}</Title>
                  <Text size="xs" c="dimmed">
                    Payroll needs every required table to have a window
                    containing the pay date. A table that ended yesterday is
                    already invisible to a run, even though its figures remain
                    in the database.
                  </Text>
                </div>
                <Badge
                  size="lg"
                  color={coverage.ready ? colors.approved : colors.problem}
                  data-testid="coverage-status"
                >
                  {coverage.ready ? "ready to run" : "cannot run"}
                </Badge>
              </Group>

              <Table data-testid="coverage-table">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Table</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Effective to</Table.Th>
                    <Table.Th style={{ textAlign: "right" }}>Days left</Table.Th>
                    <Table.Th>Source</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {coverage.tables.map((t) => (
                    <Table.Tr key={t.table_type}>
                      <Table.Td>
                        <Group gap={6}>
                          <Text size="sm">{t.label}</Text>
                          {!t.requires && (
                            <Badge size="xs" color="gray">
                              conditional
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        <Badge
                          size="xs"
                          color={
                            t.status === "ok"
                              ? colors.approved
                              : t.status === "expiring_soon"
                                ? colors.pending
                                : colors.problem
                          }
                          data-testid={`coverage-${t.table_type}`}
                        >
                          {t.status === "ok"
                            ? "ok"
                            : t.status === "expiring_soon"
                              ? "expiring soon"
                              : "missing"}
                        </Badge>
                      </Table.Td>
                      <Table.Td>{t.effective_to ?? "\u2014"}</Table.Td>
                      <Table.Td style={{ textAlign: "right" }}>
                        {t.days_remaining ?? "\u2014"}
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs" c="dimmed">
                          {t.source_date ?? "\u2014"}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>

              {coverage.expiring_soon.length > 0 && (
                <Alert color={colors.pending} data-testid="coverage-warning">
                  Expiring within {coverage.warn_days} days:{" "}
                  {coverage.expiring_soon.join(", ")}. The UIF monthly ceiling and
                  the SDL exemption threshold change by ministerial notice at
                  irregular intervals, not on 1 March, so these are worth
                  checking even when the tax tables are current.
                </Alert>
              )}

              {coverage.missing.length > 0 && (
                <Alert color={colors.problem} data-testid="coverage-blocked">
                  Payroll cannot run for this date. Missing:{" "}
                  {coverage.missing.join(", ")}. Load each version below.
                </Alert>
              )}
            </Stack>
          </Card>
        )}

        <Card withBorder data-testid="statutory-table-list">
          <Stack>
            <Group justify="space-between">
              <Title order={4}>Loaded tables</Title>
              <Group gap="xs">
                <Select
                  data={TABLE_TYPES}
                  value={editorType}
                  onChange={(v) => v && setEditorType(v)}
                  allowDeselect={false}
                  size="xs"
                  data-testid="statutory-type-select"
                />
                <Button
                  size="xs"
                  onClick={() => void openEditor(editorType)}
                  data-testid="statutory-load-version"
                >
                  Load version
                </Button>
              </Group>
            </Group>

            {tables.length > 0 && (
              <Table striped highlightOnHover data-testid="statutory-tables">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Type</Table.Th>
                    <Table.Th>Version</Table.Th>
                    <Table.Th>Tax year</Table.Th>
                    <Table.Th>Effective</Table.Th>
                    <Table.Th>Rows</Table.Th>
                    <Table.Th>Source</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {tables.map((t) => (
                    <Table.Tr key={t.id}>
                      <Table.Td>
                        {TYPE_LABEL[t.table_type] ?? t.table_type}
                      </Table.Td>
                      <Table.Td>
                        <Group gap={6}>
                          <Text size="sm">{t.version}</Text>
                          {t.is_active ? (
                            <Badge size="xs" color={colors.approved}>
                              active
                            </Badge>
                          ) : (
                            <Badge size="xs" color="gray">
                              retired
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                      <Table.Td>{t.tax_year ?? "—"}</Table.Td>
                      <Table.Td>
                        {fmtDate(t.effective_from)} → {fmtDate(t.effective_to)}
                      </Table.Td>
                      <Table.Td>{t.row_count}</Table.Td>
                      <Table.Td>
                        {t.source_date ? (
                          <Text size="xs" c="dimmed">
                            {t.source_date}
                          </Text>
                        ) : (
                          "—"
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Group gap="xs">
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            onClick={() => void openDetail(t.id)}
                            data-testid={`statutory-view-${t.version}`}
                          >
                            View
                          </Button>
                          {t.is_active && (
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              color={colors.problem}
                              onClick={() => {
                                setEndDateTarget(t);
                                setEndDateValue("");
                              }}
                              data-testid={`statutory-end-${t.version}`}
                            >
                              End-date
                            </Button>
                          )}
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Stack>
        </Card>

        {detailLoading && <Loader size="sm" />}
        {detail && (
          <Card withBorder data-testid="statutory-detail">
            <Stack>
              <Group justify="space-between">
                <Title order={5}>
                  {TYPE_LABEL[detail.table_type] ?? detail.table_type} ·{" "}
                  {detail.version}
                </Title>
                <Button
                  size="xs"
                  variant="subtle"
                  onClick={() => setDetail(null)}
                >
                  Close
                </Button>
              </Group>
              <Text size="xs" c="dimmed">
                {detail.source_document ?? "no source document recorded"}
                {detail.source_url ? ` · ${detail.source_url}` : ""}
                {detail.source_date ? ` · ${detail.source_date}` : ""}
              </Text>
              <Divider />
              <Table data-testid="statutory-detail-rows">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Key</Table.Th>
                    <Table.Th>Data</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {detail.rows.map((r) => (
                    <Table.Tr key={r.row_key}>
                      <Table.Td>{r.row_key}</Table.Td>
                      <Table.Td>
                        <Text size="xs" ff="monospace">
                          {JSON.stringify(r.row_data)}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Stack>
          </Card>
        )}
      </Stack>

      <Modal
        opened={editorOpen}
        onClose={() => setEditorOpen(false)}
        title={`Load ${TYPE_LABEL[editorType] ?? editorType} version`}
        size="xl"
        data-testid="statutory-editor"
      >
        <Stack>
          <Alert color={colors.pending}>
            Figures come from the published SARS table for the tax year. Type the
            version below to confirm; the loader rejects non-contiguous brackets,
            rates outside 0–1 and a missing HTTPS source URL.
          </Alert>

          <Textarea
            label="Document (JSON)"
            value={editorJson}
            onChange={(e) => {
              setEditorJson(e.currentTarget.value);
              setValidation(null);
            }}
            autosize
            minRows={14}
            maxRows={26}
            ff="monospace"
            data-testid="statutory-editor-json"
          />

          <Group>
            <Button
              onClick={() => void doValidate()}
              loading={busy}
              variant="light"
              data-testid="statutory-validate"
            >
              Validate
            </Button>
          </Group>

          {validation && (
            <Alert
              color={validation.ok ? colors.approved : colors.problem}
              data-testid="statutory-validation"
            >
              {validation.ok ? "Valid." : validation.errors.join(" · ")}
            </Alert>
          )}

          {validation?.diff && (
            <Card withBorder data-testid="statutory-diff">
              <Stack gap={4}>
                <Text size="sm" fw={600}>
                  Diff against the active version
                </Text>
                <Text size="xs">
                  action: {validation.diff.action}
                  {validation.diff.replaced_version
                    ? ` · replaces ${validation.diff.replaced_version}`
                    : ""}
                </Text>
                <Text size="xs" ff="monospace">
                  {JSON.stringify(validation.diff.summary)}
                </Text>
              </Stack>
            </Card>
          )}

          <TextInput
            label="Type the version to confirm"
            description={
              editorDoc && typeof editorDoc.version === "string"
                ? `Expected: ${editorDoc.version || "(version is empty in the document)"}`
                : "Set version in the document first"
            }
            value={typedVersion}
            onChange={(e) => setTypedVersion(e.currentTarget.value)}
            data-testid="statutory-typed-version"
          />

          <Group justify="flex-end">
            <Button variant="subtle" onClick={() => setEditorOpen(false)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              onClick={() => void doApply()}
              disabled={
                !validation?.ok ||
                !typedVersion ||
                typedVersion !== (editorDoc?.version ?? "")
              }
              loading={busy}
              data-testid="statutory-apply"
            >
              Apply
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal
        opened={endDateTarget !== null}
        onClose={() => setEndDateTarget(null)}
        title="End-date this version"
        data-testid="statutory-enddate-modal"
      >
        <Stack>
          <Text size="sm">
            {endDateTarget
              ? `Version ${endDateTarget.version} will stop applying after the date below. Its figures are not changed or deleted, so payroll for earlier periods still recalculates correctly.`
              : ""}
          </Text>
          <TextInput
            label="New end date (YYYY-MM-DD)"
            value={endDateValue}
            onChange={(e) => setEndDateValue(e.currentTarget.value)}
            data-testid="statutory-enddate-input"
          />
          <Group justify="flex-end">
            <Button variant="subtle" onClick={() => setEndDateTarget(null)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              onClick={() => void doEndDate()}
              disabled={!endDateValue}
              loading={busy}
              data-testid="statutory-enddate-confirm"
            >
              End-date
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Container>
  );
}