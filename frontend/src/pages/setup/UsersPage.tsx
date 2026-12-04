import { useMemo, useState } from "react";
import {
  Alert,
  Autocomplete,
  Badge,
  Button,
  Checkbox,
  Divider,
  Group,
  Loader,
  Modal,
  PasswordInput,
  ScrollArea,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { branchesApi } from "../../api/branches";
import { departmentsApi } from "../../api/departments";
import { fetchEmployees } from "../../api/employees";
import { sitesApi } from "../../api/sites";
import {
  usersApi,
  type ScopeItemIn,
  type ScopeType,
  type User,
} from "../../api/users";
import { colors } from "../../theme/colors";

// Roles seen in this tenant. Autocomplete rather than Select, because the set of
// valid roles is enforced by the backend and I have not read that list — a fixed
// dropdown would make an unlisted-but-valid role impossible to assign.
const KNOWN_ROLES = ["payroll_admin", "hr", "manager", "auditor", "employee"];

type CreateForm = {
  username: string;
  password: string;
  role: string;
  employee_id: string | null;
  is_active: boolean;
};

const EMPTY_CREATE: CreateForm = {
  username: "",
  password: "",
  role: "employee",
  employee_id: null,
  is_active: true,
};

type EditForm = {
  username: string;
  role: string;
  employee_id: string | null;
  is_active: boolean;
  newPassword: string;
  mustChangePassword: boolean;
};

function fmtLastLogin(v: string | null): string {
  if (!v) return "never";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
    `${pad(d.getHours())}:${pad(d.getMinutes())}`
  );
}

export function UsersPage() {
  const qc = useQueryClient();

  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [create, setCreate] = useState<CreateForm>(EMPTY_CREATE);

  const [editUser, setEditUser] = useState<User | null>(null);
  const [edit, setEdit] = useState<EditForm | null>(null);

  const [scopeUser, setScopeUser] = useState<User | null>(null);
  const [pickedScopes, setPickedScopes] = useState<Set<string>>(new Set());

  const [deleteUser, setDeleteUser] = useState<User | null>(null);

  const list = useQuery({ queryKey: ["users"], queryFn: usersApi.list });

  const employees = useQuery({
    queryKey: ["employees-ref"],
    queryFn: fetchEmployees,
  });

  const branches = useQuery({
    queryKey: ["branches"],
    queryFn: branchesApi.list,
  });
  const sites = useQuery({ queryKey: ["sites"], queryFn: sitesApi.list });
  const departments = useQuery({
    queryKey: ["departments"],
    queryFn: departmentsApi.list,
  });

  const scopes = useQuery({
    queryKey: ["user-scopes", scopeUser?.id],
    queryFn: () => usersApi.getScopes(scopeUser!.id),
    enabled: scopeUser !== null,
  });

  const roleOptions = useMemo(() => {
    const seen = new Set<string>(KNOWN_ROLES);
    for (const u of list.data?.items ?? []) seen.add(u.role);
    return Array.from(seen).sort();
  }, [list.data]);

  const employeeOptions = useMemo(
    () =>
      (employees.data ?? []).map((e) => ({
        value: e.id,
        label: `${e.employee_code} — ${e.first_name} ${e.last_name}`,
      })),
    [employees.data],
  );

  const createM = useMutation({
    mutationFn: usersApi.create,
    onSuccess: (u) => {
      setCreateOpen(false);
      setCreate(EMPTY_CREATE);
      setNotice(`Created ${u.username}.`);
      setErr(null);
      void qc.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e: Error) => setErr(e.message),
  });

  const patchM = useMutation({
    mutationFn: (v: { id: string; body: Parameters<typeof usersApi.patch>[1] }) =>
      usersApi.patch(v.id, v.body),
    onSuccess: (u) => {
      setEditUser(null);
      setEdit(null);
      setNotice(`Saved ${u.username}.`);
      setErr(null);
      void qc.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e: Error) =>
      setErr(
        /row_version|conflict|stale/i.test(e.message)
          ? `${e.message} — reload the page: another change was made to this user.`
          : e.message,
      ),
  });

  const deleteM = useMutation({
    mutationFn: (id: string) => usersApi.remove(id),
    onSuccess: () => {
      setDeleteUser(null);
      setNotice("User deleted.");
      setErr(null);
      void qc.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e: Error) => setErr(e.message),
  });

  const scopesM = useMutation({
    mutationFn: (v: { id: string; items: ScopeItemIn[] }) =>
      usersApi.putScopes(v.id, { items: v.items }),
    onSuccess: () => {
      setScopeUser(null);
      setPickedScopes(new Set());
      setNotice("Scopes saved.");
      setErr(null);
      void qc.invalidateQueries({ queryKey: ["user-scopes"] });
    },
    onError: (e: Error) => setErr(e.message),
  });

  const openEdit = (u: User) => {
    setErr(null);
    setNotice(null);
    setEditUser(u);
    setEdit({
      username: u.username,
      role: u.role,
      employee_id: u.employee_id,
      is_active: u.is_active,
      newPassword: "",
      mustChangePassword: u.must_change_password,
    });
  };

  const openScopes = (u: User) => {
    setErr(null);
    setNotice(null);
    setScopeUser(u);
    setPickedScopes(new Set());
  };

  // Seed the checkboxes once the user's scopes arrive.
  const scopesLoadedFor = scopes.data
    ? scopes.data.items.map((s) => `${s.scope_type}:${s.scope_id}`).join("|")
    : "";
  const [seeded, setSeeded] = useState<string>("");
  if (scopes.data && scopeUser && seeded !== scopeUser.id + scopesLoadedFor) {
    setSeeded(scopeUser.id + scopesLoadedFor);
    setPickedScopes(
      new Set(
        scopes.data.items.map((s) => `${s.scope_type}:${s.scope_id}`),
      ),
    );
  }

  const toggle = (key: string) => {
    setPickedScopes((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const scopeGroup = (
    label: string,
    type: ScopeType,
    items: Array<{ id: string; name: string; is_active?: boolean }>,
  ) => (
    <Stack gap={4}>
      <Text size="sm" fw={600}>
        {label}
      </Text>
      {items.length === 0 ? (
        <Text size="xs" c="dimmed">
          None defined.
        </Text>
      ) : (
        items.map((it) => (
          <Checkbox
            key={`${type}:${it.id}`}
            label={it.name}
            checked={pickedScopes.has(`${type}:${it.id}`)}
            onChange={() => toggle(`${type}:${it.id}`)}
          />
        ))
      )}
    </Stack>
  );

  return (
    <Stack>
      <Group justify="space-between">
        <div>
          <Title order={3}>Users</Title>
          <Text size="xs" c="dimmed">
            Login accounts. A user with no scopes is limited only by their role;
            scopes narrow what they can see to specific branches, sites or
            departments.
          </Text>
        </div>
        <Button
          onClick={() => {
            setErr(null);
            setNotice(null);
            setCreate(EMPTY_CREATE);
            setCreateOpen(true);
          }}
          data-testid="users-add"
        >
          Add user
        </Button>
      </Group>

      {err && (
        <Alert color={colors.problem} data-testid="users-error">
          {err}
        </Alert>
      )}
      {notice && <Alert color={colors.approved}>{notice}</Alert>}

      {list.isLoading ? (
        <Loader />
      ) : list.isError ? (
        <Alert color={colors.problem}>Could not load users.</Alert>
      ) : (
        <Table data-testid="users-table">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Username</Table.Th>
              <Table.Th>Role</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Employee</Table.Th>
              <Table.Th>Last login</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(list.data?.items ?? []).map((u) => (
              <Table.Tr key={u.id}>
                <Table.Td>
                  <Group gap={6}>
                    <Text size="sm">{u.username}</Text>
                    {u.must_change_password && (
                      <Badge color={colors.warning} variant="light">
                        must change pw
                      </Badge>
                    )}
                  </Group>
                </Table.Td>
                <Table.Td>{u.role}</Table.Td>
                <Table.Td>
                  <Badge
                    color={u.is_active ? colors.approved : colors.inactive}
                    variant="light"
                  >
                    {u.is_active ? "active" : "disabled"}
                  </Badge>
                </Table.Td>
                <Table.Td>
                  {u.employee_id
                    ? employeeOptions.find((o) => o.value === u.employee_id)
                        ?.label ?? u.employee_id.slice(0, 8)
                    : "—"}
                </Table.Td>
                <Table.Td>{fmtLastLogin(u.last_login_at)}</Table.Td>
                <Table.Td>
                  <Group gap={6} justify="flex-end">
                    <Button size="compact-xs" variant="default" onClick={() => openEdit(u)}>
                      Edit
                    </Button>
                    <Button size="compact-xs" variant="default" onClick={() => openScopes(u)}>
                      Scopes
                    </Button>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      color={colors.problem}
                      onClick={() => {
                        setErr(null);
                        setNotice(null);
                        setDeleteUser(u);
                      }}
                    >
                      Delete
                    </Button>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}

      {/* ---------------------------------------------------------- create */}
      <Modal
        opened={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New user"
      >
        <Stack>
          <TextInput
            label="Username"
            required
            value={create.username}
            onChange={(e) =>
              setCreate({ ...create, username: e.currentTarget.value })
            }
            data-testid="users-username"
          />
          <PasswordInput
            label="Initial password"
            required
            value={create.password}
            onChange={(e) =>
              setCreate({ ...create, password: e.currentTarget.value })
            }
            data-testid="users-password"
          />
          <Autocomplete
            label="Role"
            required
            data={roleOptions}
            value={create.role}
            onChange={(v) => setCreate({ ...create, role: v })}
            data-testid="users-role"
          />
          <Select
            label="Linked employee"
            description="Optional. Links the account to an employee record."
            data={employeeOptions}
            value={create.employee_id}
            onChange={(v) => setCreate({ ...create, employee_id: v })}
            searchable
            clearable
          />
          <Switch
            label="Active"
            checked={create.is_active}
            onChange={(e) =>
              setCreate({ ...create, is_active: e.currentTarget.checked })
            }
          />
          <Button
            onClick={() =>
              createM.mutate({
                username: create.username.trim(),
                password: create.password,
                role: create.role.trim(),
                employee_id: create.employee_id,
                is_active: create.is_active,
              })
            }
            loading={createM.isPending}
            disabled={
              create.username.trim() === "" || create.password === "" ||
              create.role.trim() === ""
            }
            data-testid="users-create"
          >
            Create user
          </Button>
        </Stack>
      </Modal>

      {/* ------------------------------------------------------------ edit */}
      <Modal
        opened={editUser !== null && edit !== null}
        onClose={() => {
          setEditUser(null);
          setEdit(null);
        }}
        title={editUser ? `Edit ${editUser.username}` : "Edit user"}
      >
        {edit && editUser && (
          <Stack>
            <TextInput
              label="Username"
              value={edit.username}
              onChange={(e) => setEdit({ ...edit, username: e.currentTarget.value })}
            />
            <Autocomplete
              label="Role"
              data={roleOptions}
              value={edit.role}
              onChange={(v) => setEdit({ ...edit, role: v })}
            />
            <Select
              label="Linked employee"
              data={employeeOptions}
              value={edit.employee_id}
              onChange={(v) => setEdit({ ...edit, employee_id: v })}
              searchable
              clearable
            />
            <Switch
              label="Active"
              checked={edit.is_active}
              onChange={(e) =>
                setEdit({ ...edit, is_active: e.currentTarget.checked })
              }
            />
            <Switch
              label="Force password change at next login"
              checked={edit.mustChangePassword}
              onChange={(e) =>
                setEdit({
                  ...edit,
                  mustChangePassword: e.currentTarget.checked,
                })
              }
            />
            <Divider label="Reset password" labelPosition="left" />
            <PasswordInput
              label="New password"
              description="Leave blank to keep the current password."
              value={edit.newPassword}
              onChange={(e) =>
                setEdit({ ...edit, newPassword: e.currentTarget.value })
              }
            />
            <Group justify="flex-end">
              <Button
                variant="default"
                onClick={() => {
                  setEditUser(null);
                  setEdit(null);
                }}
              >
                Cancel
              </Button>
              <Button
                loading={patchM.isPending}
                onClick={() =>
                  patchM.mutate({
                    id: editUser.id,
                    body: {
                      row_version: editUser.row_version,
                      username: edit.username.trim(),
                      role: edit.role.trim(),
                      employee_id: edit.employee_id,
                      is_active: edit.is_active,
                      must_change_password: edit.mustChangePassword,
                      ...(edit.newPassword !== ""
                        ? { password: edit.newPassword }
                        : {}),
                    },
                  })
                }
              >
                Save
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>

      {/* ---------------------------------------------------------- scopes */}
      <Modal
        opened={scopeUser !== null}
        onClose={() => {
          setScopeUser(null);
          setPickedScopes(new Set());
        }}
        title={scopeUser ? `Scopes — ${scopeUser.username}` : "Scopes"}
        size="lg"
      >
        <Stack>
          <Text size="xs" c="dimmed">
            Saving replaces the whole set. Ticking nothing removes every scope,
            leaving the account limited only by its role.
          </Text>
          {scopes.isLoading ? (
            <Loader size="sm" />
          ) : (
            <ScrollArea h={320}>
              <Stack>
                {scopeGroup(
                  "Branches",
                  "branch",
                  (branches.data?.items ?? []) as Array<{
                    id: string;
                    name: string;
                    is_active?: boolean;
                  }>,
                )}
                <Divider />
                {scopeGroup(
                  "Sites",
                  "site",
                  (sites.data?.items ?? []) as Array<{
                    id: string;
                    name: string;
                    is_active?: boolean;
                  }>,
                )}
                <Divider />
                {scopeGroup(
                  "Departments",
                  "department",
                  (departments.data?.items ?? []) as Array<{
                    id: string;
                    name: string;
                    is_active?: boolean;
                  }>,
                )}
              </Stack>
            </ScrollArea>
          )}
          <Group justify="flex-end">
            <Button
              variant="default"
              onClick={() => {
                setScopeUser(null);
                setPickedScopes(new Set());
              }}
            >
              Cancel
            </Button>
            <Button
              loading={scopesM.isPending}
              disabled={!scopeUser}
              onClick={() => {
                if (!scopeUser) return;
                const items: ScopeItemIn[] = Array.from(pickedScopes).map(
                  (k) => {
                    const [scope_type, scope_id] = k.split(":");
                    return { scope_type: scope_type as ScopeType, scope_id };
                  },
                );
                scopesM.mutate({ id: scopeUser.id, items });
              }}
            >
              Save scopes
            </Button>
          </Group>
        </Stack>
      </Modal>

      {/* ---------------------------------------------------------- delete */}
      <Modal
        opened={deleteUser !== null}
        onClose={() => setDeleteUser(null)}
        title="Delete user"
      >
        <Stack>
          <Text size="sm">
            Delete <strong>{deleteUser?.username}</strong>? The account is removed
            and can no longer sign in. Audit history keeps the actions it
            performed.
          </Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setDeleteUser(null)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              loading={deleteM.isPending}
              onClick={() => deleteUser && deleteM.mutate(deleteUser.id)}
              data-testid="users-delete-confirm"
            >
              Delete
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}