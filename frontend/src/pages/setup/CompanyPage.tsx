import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Divider,
  Group,
  Loader,
  Stack,
  Text,
  TextInput,
  Textarea,
  Title,
} from "@mantine/core";
import { companyApi, type Company } from "../../api/company";

type Draft = {
  legal_name: string;
  trading_name: string;
  registration_number: string;
  tax_number: string;
  paye_reference: string;
  uif_reference: string;
  sdl_reference: string;
  coida_reference: string;
  address: string;
  currency: string;
  default_timezone: string;
};

const EMPTY: Draft = {
  legal_name: "",
  trading_name: "",
  registration_number: "",
  tax_number: "",
  paye_reference: "",
  uif_reference: "",
  sdl_reference: "",
  coida_reference: "",
  address: "",
  currency: "ZAR",
  default_timezone: "Africa/Johannesburg",
};

function toDraft(c: Company): Draft {
  return {
    legal_name: c.legal_name ?? "",
    trading_name: c.trading_name ?? "",
    registration_number: c.registration_number ?? "",
    tax_number: c.tax_number ?? "",
    paye_reference: c.paye_reference ?? "",
    uif_reference: c.uif_reference ?? "",
    sdl_reference: c.sdl_reference ?? "",
    coida_reference: c.coida_reference ?? "",
    address: c.address ?? "",
    currency: c.currency ?? "ZAR",
    default_timezone: c.default_timezone ?? "Africa/Johannesburg",
  };
}

/**
 * Blank becomes null, not empty string. The columns are nullable and an empty
 * string would be a value that looks populated in a coverage report -- the same
 * class of error as a zero that looks like a paid amount.
 */
function nullable(v: string): string | null {
  const t = v.trim();
  return t === "" ? null : t;
}

export function CompanyPage() {
  const [company, setCompany] = useState<Company | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const c = await companyApi.get();
      setCompany(c);
      setDraft(toDraft(c));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the company record");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const dirty = useMemo(() => {
    if (!company) return false;
    const orig = toDraft(company);
    return (Object.keys(orig) as Array<keyof Draft>).some(
      (k) => orig[k] !== draft[k],
    );
  }, [company, draft]);

  const set = (key: keyof Draft) => (value: string) =>
    setDraft((d) => ({ ...d, [key]: value }));

  const save = async () => {
    if (!company) return;
    if (draft.legal_name.trim() === "") {
      setError("Legal name is required. It is the employer name printed on every payslip.");
      return;
    }
    setSaving(true);
    setError(null);
    setSaved(null);
    try {
      const updated = await companyApi.patch({
        legal_name: draft.legal_name.trim(),
        trading_name: nullable(draft.trading_name),
        registration_number: nullable(draft.registration_number),
        tax_number: nullable(draft.tax_number),
        paye_reference: nullable(draft.paye_reference),
        uif_reference: nullable(draft.uif_reference),
        sdl_reference: nullable(draft.sdl_reference),
        coida_reference: nullable(draft.coida_reference),
        address: nullable(draft.address),
        currency: draft.currency.trim() || "ZAR",
        default_timezone: draft.default_timezone.trim() || "Africa/Johannesburg",
        row_version: company.row_version,
      });
      setCompany(updated);
      setDraft(toDraft(updated));
      setSaved("Company details saved.");
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Save failed";
      // The backend refuses a stale row_version rather than overwriting another
      // administrator's change. Saying so is more useful than "conflict".
      setError(
        /row_version|conflict|stale/i.test(msg)
          ? `${msg} — reload before saving, another change was made to this record.`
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
          <Text size="sm">Loading company details…</Text>
        </Group>
      </Card>
    );
  }

  return (
    <Stack>
      <Card withBorder>
        <Stack>
          <div>
            <Title order={4}>Company</Title>
            <Text size="xs" c="dimmed">
              The legal entity employers and employees are contracted to. The legal
              name and the statutory references below appear on payslips and on
              statutory declarations.
            </Text>
          </div>

          {error ? (
            <Alert color="red" title="Could not save" data-testid="company-error">
              {error}
            </Alert>
          ) : null}
          {saved ? (
            <Alert color="green" data-testid="company-saved">
              {saved}
            </Alert>
          ) : null}

          <Divider label="Identity" labelPosition="left" />
          <TextInput
            label="Legal name"
            required
            value={draft.legal_name}
            onChange={(e) => set("legal_name")(e.currentTarget.value)}
            description="The registered name. Printed as the employer on every payslip."
          />
          <TextInput
            label="Trading name"
            value={draft.trading_name}
            onChange={(e) => set("trading_name")(e.currentTarget.value)}
            description="Only if it differs from the legal name."
          />
          <TextInput
            label="Registration number"
            value={draft.registration_number}
            onChange={(e) => set("registration_number")(e.currentTarget.value)}
            description="Companies Act registration number."
          />

          <Divider label="Statutory references" labelPosition="left" />
          <Text size="xs" c="dimmed">
            Supplied by SARS and the Department of Employment and Labour. Leave a
            field blank if the employer does not have that reference — do not
            invent a number.
          </Text>
          <TextInput
            label="Income tax reference (PAYE)"
            value={draft.tax_number}
            onChange={(e) => set("tax_number")(e.currentTarget.value)}
          />
          <TextInput
            label="PAYE reference"
            value={draft.paye_reference}
            onChange={(e) => set("paye_reference")(e.currentTarget.value)}
          />
          <TextInput
            label="UIF reference"
            value={draft.uif_reference}
            onChange={(e) => set("uif_reference")(e.currentTarget.value)}
          />
          <TextInput
            label="SDL reference"
            value={draft.sdl_reference}
            onChange={(e) => set("sdl_reference")(e.currentTarget.value)}
          />
          <TextInput
            label="COIDA reference"
            value={draft.coida_reference}
            onChange={(e) => set("coida_reference")(e.currentTarget.value)}
          />

          <Divider label="Address and locale" labelPosition="left" />
          <Textarea
            label="Address"
            autosize
            minRows={3}
            value={draft.address}
            onChange={(e) => set("address")(e.currentTarget.value)}
          />
          <TextInput
            label="Currency"
            value={draft.currency}
            onChange={(e) => set("currency")(e.currentTarget.value)}
            description="ISO 4217 code. ZAR for South Africa."
          />
          <TextInput
            label="Default timezone"
            value={draft.default_timezone}
            onChange={(e) => set("default_timezone")(e.currentTarget.value)}
            description="IANA name, e.g. Africa/Johannesburg. Used where a site has no timezone of its own."
          />

          <Group justify="flex-end">
            <Button
              variant="default"
              onClick={() => company && setDraft(toDraft(company))}
              disabled={!dirty || saving}
            >
              Discard changes
            </Button>
            <Button onClick={() => void save()} loading={saving} disabled={!dirty}>
              Save company details
            </Button>
          </Group>

          <Text size="xs" c="dimmed">
            Record version {company?.row_version ?? "—"}. A save is refused if
            somebody else changed this record first.
          </Text>
        </Stack>
      </Card>
    </Stack>
  );
}