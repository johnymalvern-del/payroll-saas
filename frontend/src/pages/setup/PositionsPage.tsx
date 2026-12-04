import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Loader,
  Modal,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { positionsApi, type Position } from "../../api/positions";
import { colors } from "../../theme/colors";

type Draft = {
  name: string;
  code: string;
  department_id: string | null;
};

const EMPTY: Draft = { name: "", code: "", department_id: null };

/**
 * Positions screen.
 *
 * Deactivation is the primary "remove" action, not delete. POST /positions/{id}
 * DELETE refuses with 409 position_in_use once an employee holds the position,
 * and from Phase 2 they will. is_active is the soft-delete the rest of the org
 * structure already uses.
 *
 * Every write sends row_version, because the server rejects a stale one.
 */
export function PositionsPage() {
  const [rows, setRows] = useState<Position[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [showInactive, setShowInactive] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const [editing, setEditing] = useState<Position | null>(null);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<Draft>(EMPTY);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await positionsApi.list({
        q: query.trim() || undefined,
        active_only: !showInactive,
        limit: 200,
      });
      setRows(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load positions");
    } finally {
      setLoading(false);
    }
  }, [query, showInactive]);

  useEffect(() => {
    void load();
  }, [load]);

  const openCreate = () => {
    setDraft(EMPTY);
    setCreating(true);
    setEditing(null);
    setError(null);
  };

  const openEdit = (p: Position) => {
    setDraft({ name: p.name, code: p.code, department_id: p.department_id });
    setEditing(p);
    setCreating(false);
    setError(null);
  };

  const close = () => {
    setCreating(false);
    setEditing(null);
  };

  const save = async () => {
    setBusy("save");
    setError(null);
    setNotice(null);
    try {
      if (creating) {
        await positionsApi.create({
          name: draft.name.trim(),
          code: draft.code.trim(),
          department_id: draft.department_id,
        });
        setNotice(`Created ${draft.code.trim()}.`);
      } else if (editing) {
        await positionsApi.patch(editing.id, {
          row_version: editing.row_version,
          name: draft.name.trim(),
          code: draft.code.trim(),
          department_id: draft.department_id,
        });
        setNotice(`Saved ${draft.code.trim()}.`);
      }
      close();
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Save failed";
      setError(
        /changed by someone else|row_version/i.test(msg)
          ? `${msg} — reload the list; this row was edited elsewhere.`
          : msg,
      );
    } finally {
      setBusy(null);
    }
  };

  const toggleActive = async (p: Position) => {
    setBusy(p.id);
    setError(null);
    setNotice(null);
    try {
      await positionsApi.patch(p.id, {
        row_version: p.row_version,
        is_active: !p.is_active,
      });
      setNotice(
        p.is_active
          ? `Deactivated ${p.code}. Existing links are untouched.`
          : `Reactivated ${p.code}.`,
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not change status");
    } finally {
      setBusy(null);
    }
  };

  const canSave = useMemo(
    () => draft.name.trim() !== "" && draft.code.trim() !== "",
    [draft],
  );

  return (
    <Stack>
      <Card withBorder>
        <Stack>
          <Group justify="space-between" align="flex-end">
            <div>
              <Title order={4}>Positions</Title>
              <Text size="xs" c="dimmed">
                A job position has a stable code, so headcount and pay bands can
                be reported by role. An employee's job title stays as free text
                until they are linked to a position.
              </Text>
            </div>
            <Button onClick={openCreate} data-testid="pos-new">
              New position
            </Button>
          </Group>

          <Group align="flex-end">
            <TextInput
              label="Search"
              placeholder="Name or code"
              value={query}
              onChange={(e) => setQuery(e.currentTarget.value)}
              style={{ flex: 1 }}
            />
            <Switch
              label="Show inactive"
              checked={showInactive}
              onChange={(e) => setShowInactive(e.currentTarget.checked)}
            />
          </Group>

          {error ? (
            <Alert color={colors.problem} data-testid="pos-error">
              {error}
            </Alert>
          ) : null}
          {notice ? (
            <Alert color={colors.approved} data-testid="pos-notice">
              {notice}
            </Alert>
          ) : null}

          {loading ? (
            <Group>
              <Loader size="sm" />
              <Text size="sm">Loading positions…</Text>
            </Group>
          ) : rows.length === 0 ? (
            <Text size="sm" c="dimmed" data-testid="pos-empty">
              No positions yet. Create one to start reporting headcount by role.
            </Text>
          ) : (
            <Table striped highlightOnHover data-testid="pos-table">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Code</Table.Th>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((p) => (
                  <Table.Tr key={p.id} data-testid={`pos-row-${p.code}`}>
                    <Table.Td>
                      <Text size="sm" ff="monospace">
                        {p.code}
                      </Text>
                    </Table.Td>
                    <Table.Td>{p.name}</Table.Td>
                    <Table.Td>
                      <Badge color={p.is_active ? colors.approved : "gray"}>
                        {p.is_active ? "active" : "inactive"}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      <Group gap="xs" justify="flex-end">
                        <Button
                          size="compact-xs"
                          variant="default"
                          onClick={() => openEdit(p)}
                        >
                          Edit
                        </Button>
                        <Button
                          size="compact-xs"
                          variant="subtle"
                          color={p.is_active ? colors.problem : colors.approved}
                          loading={busy === p.id}
                          onClick={() => void toggleActive(p)}
                        >
                          {p.is_active ? "Deactivate" : "Reactivate"}
                        </Button>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}

          <Text size="xs" c="dimmed">
            {rows.length} shown. Deactivating keeps every existing link and hides
            the position from new assignments; deleting is refused once an
            employee holds it.
          </Text>
        </Stack>
      </Card>

      <Modal
        opened={creating || editing !== null}
        onClose={close}
        title={creating ? "New position" : "Edit position"}
      >
        <Stack>
          <TextInput
            label="Code"
            description="Unique, case-insensitive. MANAGER and manager are the same code."
            required
            value={draft.code}
            onChange={(e) =>
              setDraft((d) => ({ ...d, code: e.currentTarget.value }))
            }
            data-testid="pos-field-code"
          />
          <TextInput
            label="Name"
            required
            value={draft.name}
            onChange={(e) =>
              setDraft((d) => ({ ...d, name: e.currentTarget.value }))
            }
            data-testid="pos-field-name"
          />
          <TextInput
            label="Department id"
            description="Optional. Leave blank for a role that is not owned by one department."
            value={draft.department_id ?? ""}
            onChange={(e) =>
              setDraft((d) => ({
                ...d,
                department_id: e.currentTarget.value.trim() || null,
              }))
            }
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>
              Cancel
            </Button>
            <Button
              onClick={() => void save()}
              loading={busy === "save"}
              disabled={!canSave}
              data-testid="pos-save"
            >
              {creating ? "Create" : "Save"}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}