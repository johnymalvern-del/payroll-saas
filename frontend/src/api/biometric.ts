import { getAccessToken } from "./client";
import { getTenantSlug } from "./tenant";

const BASE = "/api/v1";

/**
 * An API error carrying the server's machine-readable code.
 *
 * The enrolment screen must distinguish "no approval record" from "no provider
 * configured" from "employee has not consented" -- different fixes, different
 * people. The message alone is not a contract; `code` is the server's.
 */
export class BiometricApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "BiometricApiError";
    this.code = code;
    this.status = status;
  }
}

export type ConsentRecord = {
  id: string;
  employee_id: string;
  consent_text_version: string;
  accepted_at: string;
  captured_by: string | null;
  method: string;
  withdrawn_at: string | null;
  withdrawn_by: string | null;
};

export type EnrolmentRecord = {
  id: string;
  employee_id: string;
  method: string;
  vendor: string;
  template_version: string;
  enrolled_at: string;
  revoked_at: string | null;
  last_verified_at?: string | null;
};

export type BiometricStatus = {
  employee_id: string;
  has_consent: boolean;
  consent: ConsentRecord | null;
  enrolment: EnrolmentRecord | null;
  biometric_active: boolean;
  unavailable_reason: string | null;
  /** Both modalities independently, when the server reports them. */
  modalities?: Record<string, EnrolmentRecord | null>;
  history?: EnrolmentRecord[];
  capabilities?: { face: boolean; fingerprint: boolean; liveness: boolean };
  development_approval?: boolean;
};

export type EnrolmentCreated = {
  id: string;
  employee_id: string;
  biometric_type: string;
  method: string;
  vendor: string;
  template_version: string;
  enrolled_at: string;
  consent_id: string;
  replaced_existing: boolean;
};

function headers(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  const slug = getTenantSlug();
  if (slug) h["X-Tenant-Slug"] = slug;
  const tok = getAccessToken();
  if (tok) h["Authorization"] = `Bearer ${tok}`;
  return h;
}

async function toError(res: Response): Promise<BiometricApiError> {
  const body = await res.json().catch(() => ({}));
  const err = (body as { error?: { code?: string; message?: string } })?.error;
  return new BiometricApiError(
    err?.code ?? "request_failed",
    err?.message ?? `HTTP ${res.status}`,
    res.status,
  );
}

export async function fetchBiometricStatus(
  employeeId: string,
): Promise<BiometricStatus> {
  const res = await fetch(
    `${BASE}/employees/${encodeURIComponent(employeeId)}/biometric-status`,
    { credentials: "include", headers: headers() },
  );
  if (!res.ok) throw await toError(res);
  return (await res.json()) as BiometricStatus;
}

export async function grantConsent(
  employeeId: string,
  consentTextVersion = "v1",
): Promise<ConsentRecord> {
  const res = await fetch(
    `${BASE}/employees/${encodeURIComponent(employeeId)}/biometric-consent`,
    {
      method: "POST",
      credentials: "include",
      headers: headers(),
      body: JSON.stringify({
        consent_text_version: consentTextVersion,
        method: "digital",
      }),
    },
  );
  if (!res.ok) throw await toError(res);
  return (await res.json()) as ConsentRecord;
}

/**
 * Withdraw consent.
 *
 * Also revokes any enrolment that depended on it -- withdrawal and revocation
 * are one transaction, because a consent row that is withdrawn while the
 * enrolment stays live is exactly the divergent state biometric_verify refuses.
 */
export async function withdrawConsent(
  employeeId: string,
  reason: string | null,
): Promise<ConsentRecord> {
  const res = await fetch(
    `${BASE}/employees/${encodeURIComponent(employeeId)}/biometric-consent/withdraw`,
    {
      method: "POST",
      credentials: "include",
      headers: headers(),
      body: JSON.stringify({ reason }),
    },
  );
  if (!res.ok) throw await toError(res);
  return (await res.json()) as ConsentRecord;
}

export async function enrolFace(
  employeeId: string,
  args: { templateBase64: string; vendor: string; templateVersion: string },
): Promise<EnrolmentCreated> {
  const res = await fetch(
    `${BASE}/employees/${encodeURIComponent(employeeId)}/biometric-enrolment`,
    {
      method: "POST",
      credentials: "include",
      headers: headers(),
      body: JSON.stringify({
        biometric_type: "face",
        template_base64: args.templateBase64,
        vendor: args.vendor,
        template_version: args.templateVersion,
      }),
    },
  );
  if (!res.ok) throw await toError(res);
  return (await res.json()) as EnrolmentCreated;
}

/**
 * Revoke one modality without withdrawing consent.
 *
 * Distinct from withdrawConsent: an employee may want their face removed while
 * keeping consent on record for later re-enrolment, or may move from face to
 * fingerprint. The consent row stays; only the template stops being usable.
 */
export async function revokeModality(
  employeeId: string,
  biometricType: "face" | "fingerprint",
): Promise<void> {
  const res = await fetch(
    `${BASE}/employees/${encodeURIComponent(employeeId)}/biometric-enrolment/revoke`,
    {
      method: "POST",
      credentials: "include",
      headers: headers(),
      body: JSON.stringify({ biometric_type: biometricType }),
    },
  );
  if (!res.ok) throw await toError(res);
}