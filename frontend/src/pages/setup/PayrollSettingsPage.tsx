import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Divider,
  Group,
  Loader,
  NumberInput,
  SimpleGrid,
  Stack,
  Switch,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import {
  payrollSettingsApi,
  type PayrollSettings,
  type PayrollSettingsPatch,
} from "../../api/payrollSettings";
import { colors } from "../../theme/colors";

type Kind = "text" | "number" | "bool";

type FieldSpec = {
  key: keyof PayrollSettingsPatch & string;
  label: string;
  group: string;
  kind: Kind;
  help: string;
};

/**
 * The writable fields, in the order an administrator thinks about them.
 *
 * Every one of these exists in PayrollSettingsPatchIn, verified from the schema
 * module rather than assumed. A control is still only rendered when the GET
 * response also carries the key, so the form can never post a field the endpoint
 * does not return.
 *
 * Not rendered here:
 *   attendance_earning_map  writable, but a dict of 16 attendance outcomes to
 *                           earning codes. It needs its own structured editor;
 *                           a JSON textarea would let one typo reprice hours.
 *   sick_leave_codes        writable list; same reasoning.
 *   demo_values             writable by the API but deliberately excluded: it
 *                           changes the status of every figure the product
 *                           reports.
 */
const FIELD_SPECS: FieldSpec[] = [
  {
    key: "sdl_applies",
    label: "SDL applies",
    group: "Statutory",
    kind: "bool",
    help: "Skills Development Levy. Off means SDL is charged at zero on every payslip.",
  },
  {
    key: "net_pay_floor",
    label: "Net pay floor",
    group: "Statutory",
    kind: "number",
    help: "Minimum net pay. Zero allows a payslip to show that nothing is owed.",
  },
  {
    key: "public_holiday_paid",
    label: "Public holidays paid",
    group: "Statutory",
    kind: "bool",
    help: "Whether an unworked public holiday is paid by default.",
  },
  {
    key: "public_holiday_unworked_monthly",
    label: "Unworked public holiday (monthly staff)",
    group: "Statutory",
    kind: "text",
    help: "How a monthly employee is treated for an unworked public holiday.",
  },
  {
    key: "unpaid_day_behaviour",
    label: "Unpaid day behaviour",
    group: "Unpaid time",
    kind: "text",
    help: "What happens to an absence with no paid leave behind it.",
  },
  {
    key: "unpaid_day_formula_code",
    label: "Unpaid day formula",
    group: "Unpaid time",
    kind: "text",
    help: "Formula code used to price an unpaid day, if one is configured.",
  },
  {
    key: "monthly_hourly_derivation_formula_code",
    label: "Monthly to hourly derivation formula",
    group: "Unpaid time",
    kind: "text",
    help: "How a monthly salary becomes an hourly rate for overtime and absences.",
  },
  {
    key: "net_estimate_method",
    label: "Net estimate method",
    group: "Unpaid time",
    kind: "text",
    help: "How the engine estimates net pay before final figures are known.",
  },
  {
    key: "age_reference_date",
    label: "Age reference date",
    group: "Derivation",
    kind: "text",
    help: "Which date determines an employee's age. Affects rebates and thresholds.",
  },
  {
    key: "leave_authoritative_source",
    label: "Leave authoritative source",
    group: "Leave",
    kind: "text",
    help: "Which record the engine trusts when leave and attendance disagree.",
  },
  {
    key: "leave_earning_for_monthly",
    label: "Paid leave earning for monthly staff",
    group: "Leave",
    kind: "bool",
    help: "Whether paid leave produces its own earning line for a monthly employee.",
  },
  {
    key: "leave_escalation_days",
    label: "Leave escalation after (days)",
    group: "Leave",
    kind: "number",
    help: "How long an unapproved leave request may wait before it is escalated.",
  },
  {
    key: "leave_cycle_fixed_anchor",
    label: "Leave cycle anchor date",
    group: "Leave",
    kind: "text",
    help: "Fixed leave-cycle start date if it is not anchored to hire date. Format YYYY-MM-DD.",
  },
  {
    key: "advance_max_pct",
    label: "Advance maximum",
    group: "Advances",
    kind: "number",
    help: "Largest advance allowed, as a percentage of the period's earnings.",
  },
  {
    key: "advance_hard_cap",
    label: "Advance hard cap",
    group: "Advances",
    kind: "number",
    help: "Absolute ceiling on an advance, regardless of percentage.",
  },
];

const GROUPS = ["Statutory", "Unpaid time", "Derivation", "Leave", "Advances"];

/** Draft values are primitives so every input stays controlled. */
type DraftValue = string | boolean | null;
type Draft = Record<string, DraftValue>;

function toDraft(s: PayrollSettings): Draft {
  const d: Draft = {};
  for (const spec of FIELD_SPECS) {
    const raw = (s as unknown as Record<string, unknown>)[spec.key];
    if (spec.kind === "bool") {
      d[spec.key] = raw === true;
    } else if (raw === null || raw === undefined) {
      d[spec.key] = "";
    } else {
      d[spec.key] = String(raw);
    }
  }
  return d;
}

function asInputValue(v: DraftValue): string | number {
  if (v === null || typeof v === "boolean") return "";
  return v;
}

function nullableText(v: DraftValue): string | null {
  const t = String(v ?? "").trim();
  return t === "" ? null : t;
}

function nullableNumber(v: DraftValue): number | null {
  const t = String(v ?? "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

export function PayrollSettingsPage() {
  const qc = useQueryClient();

  const [settings, setSettings] = useState<PayrollSettings | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const s = await payrollSettingsApi.get();
      setSettings(s);
      setDraft(toDraft(s));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load payroll settings");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const present = useMemo(
    () =>
      FIELD_SPECS.filter(
        (f) =>
          settings !== null &&
          Object.prototype.hasOwnProperty.call(settings, f.key),
      ),
    [settings],
  );

  const changed = useMemo(() => {
    if (!settings) return [] as string[];
    const orig = toDraft(settings);
    return present
      .map((f) => f.key)
      .filter((k) => String(orig[k]) !== String(draft[k]));
  }, [settings, draft, present]);

  const set = (key: string, value: DraftValue) =>
    setDraft((d) => ({ ...d, [key]: value }));

  const save = async () => {
    if (!settings) return;
    setSaving(true);
    setError(null);
    setSaved(null);
    try {
      // Typed as PayrollSettingsPatch, not Record<string, unknown>: the server
      // requires row_version and refuses a stale one, so the type has to carry it.
      const body: PayrollSettingsPatch = { row_version: settings.row_version };
      for (const spec of present) {
        if (!changed.includes(spec.key as string)) continue;
        const value = draft[spec.key as string] ?? null;
        if (spec.kind === "bool") {
          (body as Record<string, unknown>)[spec.key] = value === true;
        } else if (spec.kind === "number") {
          (body as Record<string, unknown>)[spec.key] = nullableNumber(value);
        } else {
          (body as Record<string, unknown>)[spec.key] = nullableText(value);
        }
      }
      const updated = await payrollSettingsApi.patch(body);
      setSettings(updated);
      setDraft(toDraft(updated));
      setSaved(`Saved ${changed.length} change(s).`);
      void qc.invalidateQueries({ queryKey: ["payroll-settings"] });
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Save failed";
      setError(
        /row_version|conflict|stale/i.test(msg)
          ? `${msg} — reload the page: these settings were changed elsewhere.`
          : msg,
      );
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <Card withBorder>
        <Group>
          <Loader size="sm" />
          <Text size="sm">Loading payroll settings…</Text>
        </Group>
      </Card>
    );
  }

  const renderField = (spec: FieldSpec) => {
    const value = draft[spec.key as string] ?? null;

    if (spec.kind === "bool") {
      return (
        <Switch
          key={spec.key}
          label={spec.label}
          description={spec.help}
          checked={value === true}
          onChange={(e) => set(spec.key as string, e.currentTarget.checked)}
          data-testid={`ps-${spec.key}`}
        />
      );
    }

    if (spec.kind === "number") {
      return (
        <NumberInput
          key={spec.key}
          label={spec.label}
          description={spec.help}
          value={asInputValue(value)}
          onChange={(v) =>
            set(spec.key as string, v === "" || v === undefined ? "" : String(v))
          }
          decimalScale={4}
          data-testid={`ps-${spec.key}`}
        />
      );
    }

    return (
      <TextInput
        key={spec.key}
        label={spec.label}
        description={spec.help}
        value={typeof value === "string" ? value : ""}
        onChange={(e) => set(spec.key as string, e.currentTarget.value)}
        data-testid={`ps-${spec.key}`}
      />
    );
  };

  return (
    <Stack>
      <Card withBorder>
        <Stack>
          <div>
            <Title order={4}>Payroll settings</Title>
            <Text size="xs" c="dimmed">
              These values change how the calculation engine behaves for every
              employee. Each save is audited against the user who made it.
            </Text>
          </div>

          {error ? (
            <Alert color={colors.problem} data-testid="ps-error">
              {error}
            </Alert>
          ) : null}
          {saved ? (
            <Alert color={colors.approved} data-testid="ps-saved">
              {saved}
            </Alert>
          ) : null}

          {GROUPS.map((group) => {
            const fields = present.filter((f) => f.group === group);
            if (fields.length === 0) return null;
            return (
              <div key={group}>
                <Divider label={group} labelPosition="left" />
                <Stack mt="sm">{fields.map((f) => renderField(f))}</Stack>
              </div>
            );
          })}

          <Group justify="flex-end">
            <Button
              variant="default"
              onClick={() => settings && setDraft(toDraft(settings))}
              disabled={changed.length === 0 || saving}
            >
              Discard changes
            </Button>
            <Button
              onClick={() => void save()}
              loading={saving}
              disabled={changed.length === 0}
              data-testid="ps-save"
            >
              Save settings{changed.length > 0 ? ` (${changed.length})` : ""}
            </Button>
          </Group>

          <Text size="xs" c="dimmed">
            Record version {settings?.row_version ?? "—"}. A save is refused if
            somebody else changed these settings first.
          </Text>
        </Stack>
      </Card>

      <Card withBorder>
        <Stack gap={6}>
          <Title order={5}>Configured, read-only</Title>
          <Text size="xs" c="dimmed">
            Writable through the API but not editable here, because they need
            their own structured editor — an accidental edit would change how hours
            and leave are priced.
          </Text>
          {settings ? (
            <SimpleGrid cols={{ base: 1, sm: 2 }}>
              <Text size="sm">
                attendance earning map:{" "}
                <strong>
                  {Object.keys(settings.attendance_earning_map ?? {}).length} mapping(s)
                </strong>{" "}
                — decides which earning type each attendance outcome is paid as
              </Text>
              <Text size="sm">
                sick leave codes:{" "}
                <strong>{(settings.sick_leave_codes ?? []).length} code(s)</strong>
              </Text>
              <Text size="sm">
                demo values:{" "}
                <strong>{String(settings.demo_values)}</strong> — changes the status
                of every figure the product reports
              </Text>
              <Text size="sm">
                last accrual run:{" "}
                <strong>{settings.last_accrual_run_at ?? "never"}</strong>
              </Text>
            </SimpleGrid>
          ) : null}
        </Stack>
      </Card>
    </Stack>
  );
}