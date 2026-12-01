import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Loader,
  Modal,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { startCamera, type CameraHandle } from "../lib/camera";
import {
  TEMPLATE_VERSION,
  VENDOR,
  captureEmbedding,
  embeddingToBase64,
} from "../lib/faceEmbedding";
import {
  BiometricApiError,
  enrolFace,
  fetchBiometricStatus,
  grantConsent,
  revokeModality,
  withdrawConsent,
  type BiometricStatus,
  type EnrolmentRecord,
} from "../api/biometric";
import { colors } from "../theme/colors";

/**
 * Every refusal the server can return, with its own message.
 *
 * Collapsing them into "enrolment failed" sends an HR user to the wrong place:
 * an unsigned approval is a legal task, a disabled deployment is an operator
 * task, an absent SDK is a procurement task, missing consent is a conversation
 * with the employee.
 */
const REFUSALS: Record<string, string> = {
  biometric_enrolment_disabled:
    "Biometric enrolment is switched off for this deployment. An operator must enable it after the approval record is signed.",
  biometric_not_approved:
    "No signed biometric approval is on record for this company. Enrolment cannot begin until it is.",
  biometric_approval_tampered:
    "The approval document no longer matches the approval on record. Blocked until this is investigated.",
  biometric_approval_expired:
    "The biometric approval has expired and must be renewed.",
  biometric_approval_scope:
    "This employee or site is not covered by the biometric approval.",
  biometric_consent_missing:
    "This employee has not consented to biometric processing. Record consent first.",
  biometric_not_configured:
    "No face-matching provider is configured on this server. Enrolment is unavailable.",
  biometric_encryption_failed:
    "The template could not be encrypted, so nothing was stored. This is a server configuration problem.",
  biometric_vendor_mismatch:
    "The captured template does not match the configured provider.",
  biometric_template_version_mismatch:
    "The template was produced by a different model version than the server expects.",
  biometric_template_invalid:
    "The captured embedding was not usable. Try again with better lighting.",
  consent_already_active: "This employee already has an active consent record.",
  no_active_consent: "This employee has no active consent to withdraw.",
  biometric_modality_not_enrolled: "There is no live enrolment for that modality.",
};

function refusalText(e: unknown, fallback: string): string {
  if (e instanceof BiometricApiError) return REFUSALS[e.code] ?? e.message;
  return fallback;
}

function fmt(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

type Props = {
  employeeId: string;
  employeeLabel?: string;
  onChanged?: () => void;
};

type Modality = "face" | "fingerprint";

const MODALITY_LABEL: Record<Modality, string> = {
  face: "Face",
  fingerprint: "Fingerprint",
};

export function BiometricPanel({ employeeId, employeeLabel, onChanged }: Props) {
  const [status, setStatus] = useState<BiometricStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [confirmReplace, setConfirmReplace] = useState(false);
  const [confirmRevokeModality, setConfirmRevokeModality] =
    useState<Modality | null>(null);
  const [confirmRevokeAll, setConfirmRevokeAll] = useState(false);
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const cameraRef = useRef<CameraHandle | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await fetchBiometricStatus(employeeId));
    } catch (e) {
      setErrorMsg(refusalText(e, "Could not read biometric status."));
    } finally {
      setLoading(false);
    }
  }, [employeeId]);

  useEffect(() => {
    void reload();
    return () => {
      cameraRef.current?.stop();
    };
  }, [reload]);

  const stopCamera = () => {
    cameraRef.current?.stop();
    cameraRef.current = null;
    setCameraOn(false);
  };

  const beginCamera = async () => {
    setCameraError(null);
    setErrorMsg(null);
    setInfoMsg(null);
    if (!videoRef.current) return;

    // getUserMedia requires a secure context. Plain http:// on a LAN IP is not
    // one, so the browser refuses without ever showing a permission prompt --
    // which reads as "the app is broken" when the page is simply insecure.
    if (typeof window !== "undefined" && window.isSecureContext === false) {
      setCameraError(
        "The camera needs a secure connection. Open this page over https:// or on localhost.",
      );
      return;
    }

    try {
      cameraRef.current = await startCamera(videoRef.current);
      setCameraOn(true);
    } catch (e) {
      const name = (e as { name?: string })?.name ?? "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        setCameraError(
          "Camera permission was refused. Allow it in the browser settings.",
        );
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        setCameraError("No camera was found on this device.");
      } else if (name === "NotReadableError") {
        setCameraError(
          "The camera is being used by another app. Close it and try again.",
        );
      } else {
        setCameraError(`The camera could not be started (${name || "unknown"}).`);
      }
      setCameraOn(false);
    }
  };

  const recordConsent = async () => {
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await grantConsent(employeeId);
      setInfoMsg("Consent recorded.");
      await reload();
      onChanged?.();
    } catch (e) {
      setErrorMsg(refusalText(e, "Could not record consent."));
    } finally {
      setBusy(false);
    }
  };

  const doEnrol = async () => {
    if (!videoRef.current) return;
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    setCameraError(null);

    const captured = await captureEmbedding(videoRef.current);
    if (!captured.ok) {
      setCameraError(
        captured.reason === "no_face"
          ? "No face detected. Move closer and keep your face well lit."
          : captured.reason === "multiple_faces"
            ? "More than one face in view. Only the employee should be in frame."
            : "The face model could not load. Model files may be missing on the server.",
      );
      setBusy(false);
      return;
    }

    try {
      const out = await enrolFace(employeeId, {
        templateBase64: embeddingToBase64(captured.descriptor),
        vendor: VENDOR,
        templateVersion: TEMPLATE_VERSION,
      });
      stopCamera();
      setInfoMsg(
        out.replaced_existing
          ? "Enrolment replaced. The previous template no longer works."
          : "Enrolled. The template is stored encrypted on the server.",
      );
      await reload();
      onChanged?.();
    } catch (e) {
      setErrorMsg(refusalText(e, "Enrolment failed."));
    } finally {
      setBusy(false);
    }
  };

  const revokeOne = async (modality: Modality) => {
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await revokeModality(employeeId, modality);
      setInfoMsg(`${MODALITY_LABEL[modality]} enrolment revoked. Consent is unchanged.`);
      await reload();
      onChanged?.();
    } catch (e) {
      setErrorMsg(refusalText(e, "Could not revoke."));
    } finally {
      setBusy(false);
    }
  };

  const revokeEverything = async () => {
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await withdrawConsent(employeeId, "Withdrawn from the biometrics panel");
      setInfoMsg(
        "Consent withdrawn and all enrolments revoked. The employee can still use a PIN.",
      );
      await reload();
      onChanged?.();
    } catch (e) {
      setErrorMsg(refusalText(e, "Could not withdraw consent."));
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <Card withBorder>
        <Group>
          <Loader size="sm" />
          <Text size="sm">Reading biometric status…</Text>
        </Group>
      </Card>
    );
  }

  const caps = status?.capabilities ?? { face: false, fingerprint: false, liveness: false };
  const modalities = status?.modalities ?? { face: null, fingerprint: null };
  const faceLive = modalities.face != null && modalities.face.revoked_at === null;
  const fingerLive =
    modalities.fingerprint != null && modalities.fingerprint.revoked_at === null;
  const anyLive = faceLive || fingerLive;
  const hasConsent = status?.has_consent ?? false;
  const history = status?.history ?? [];

  return (
    <Card withBorder data-testid="biometric-panel">
      <Stack>
        <Group justify="space-between">
          <Title order={4}>Biometrics</Title>
          <Group gap="xs">
            {faceLive && <Badge color={colors.approved}>Face</Badge>}
            {fingerLive && <Badge color={colors.approved}>Fingerprint</Badge>}
            {hasConsent && !anyLive && <Badge color={colors.pending}>Consent only</Badge>}
            {!hasConsent && <Badge color="gray">Not set up</Badge>}
          </Group>
        </Group>

        {employeeLabel && (
          <Text size="sm" c="dimmed">
            {employeeLabel}
          </Text>
        )}

        {status?.development_approval && (
          <Alert color={colors.pending} data-testid="bio-dev-approval">
            Development approval — not a signed record.
          </Alert>
        )}

        {errorMsg && (
          <Alert color={colors.problem} data-testid="bio-error">
            {errorMsg}
          </Alert>
        )}
        {infoMsg && (
          <Alert color={colors.approved} data-testid="bio-info">
            {infoMsg}
          </Alert>
        )}

        <Divider label="Consent" labelPosition="left" />
        {hasConsent ? (
          <Text size="sm" data-testid="bio-consent-state">
            Recorded {fmt(status?.consent?.accepted_at)} · version{" "}
            {status?.consent?.consent_text_version ?? "—"} · via{" "}
            {status?.consent?.method ?? "—"}
          </Text>
        ) : (
          <Text size="sm" c="dimmed" data-testid="bio-consent-state">
            No consent recorded. Capture is not permitted until consent exists.
          </Text>
        )}

        <Divider label="Enrolment" labelPosition="left" />
        <Table data-testid="bio-modalities">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Modality</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Enrolled</Table.Th>
              <Table.Th>Last verified</Table.Th>
              <Table.Th>Provider</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(["face", "fingerprint"] as Modality[]).map((m) => {
              const rec: EnrolmentRecord | null = modalities[m] ?? null;
              const live = rec != null && rec.revoked_at === null;
              const available = m === "face" ? caps.face : caps.fingerprint;
              return (
                <Table.Tr key={m}>
                  <Table.Td>{MODALITY_LABEL[m]}</Table.Td>
                  <Table.Td>
                    {!available ? (
                      <Text size="xs" c="dimmed">
                        Not available on this server
                      </Text>
                    ) : live ? (
                      "Enrolled"
                    ) : (
                      <Text size="xs" c="dimmed">
                        Not enrolled
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{live ? fmt(rec?.enrolled_at) : "—"}</Table.Td>
                  <Table.Td>{live ? fmt(rec?.last_verified_at) : "—"}</Table.Td>
                  <Table.Td>
                    {live ? `${rec?.vendor} · ${rec?.template_version}` : "—"}
                  </Table.Td>
                  <Table.Td>
                    {live && (
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        color={colors.problem}
                        onClick={() => setConfirmRevokeModality(m)}
                        disabled={busy}
                        data-testid={`bio-revoke-${m}`}
                      >
                        Revoke
                      </Button>
                    )}
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>

        <Divider label="Capture" labelPosition="left" />

        <video
          ref={videoRef}
          style={{ width: "100%", maxWidth: 320, background: "#000" }}
          muted
          playsInline
          data-testid="bio-video"
        />
        {cameraError && (
          <Alert color={colors.pending} data-testid="bio-camera-error">
            {cameraError}
          </Alert>
        )}

        <Group>
          {!hasConsent && (
            <Button
              onClick={recordConsent}
              disabled={busy}
              data-testid="bio-record-consent"
            >
              Record consent
            </Button>
          )}

          {hasConsent && !cameraOn && (
            <Button
              onClick={beginCamera}
              disabled={busy || !caps.face}
              data-testid="bio-start-camera"
            >
              {faceLive ? "Start camera to replace" : "Start camera to enrol"}
            </Button>
          )}

          {hasConsent && cameraOn && (
            <>
              <Button
                onClick={faceLive ? () => setConfirmReplace(true) : doEnrol}
                disabled={busy}
                data-testid="bio-capture"
              >
                {faceLive ? "Replace face" : "Enrol face"}
              </Button>
              <Button
                variant="subtle"
                onClick={stopCamera}
                disabled={busy}
                data-testid="bio-stop-camera"
              >
                Stop camera
              </Button>
            </>
          )}

          {hasConsent && (
            <Button
              variant="light"
              color={colors.problem}
              onClick={() => setConfirmRevokeAll(true)}
              disabled={busy}
              data-testid="bio-withdraw-consent"
            >
              Withdraw consent
            </Button>
          )}
        </Group>

        <Text size="xs" c="dimmed">
          The face descriptor is computed on this device; the image never leaves
          it. Liveness is not checked — a photograph will match — so a match is
          evidence for review, not proof of presence.
        </Text>

        {history.length > 0 && (
          <>
            <Divider label="History" labelPosition="left" />
            <Table data-testid="bio-history">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Modality</Table.Th>
                  <Table.Th>Enrolled</Table.Th>
                  <Table.Th>Revoked</Table.Th>
                  <Table.Th>Provider</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {history.map((h) => (
                  <Table.Tr key={h.id}>
                    <Table.Td>{MODALITY_LABEL[h.method as Modality] ?? h.method}</Table.Td>
                    <Table.Td>{fmt(h.enrolled_at)}</Table.Td>
                    <Table.Td>{fmt(h.revoked_at)}</Table.Td>
                    <Table.Td>
                      {h.vendor} · {h.template_version}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </>
        )}
      </Stack>

      <Modal
        opened={confirmReplace}
        onClose={() => setConfirmReplace(false)}
        title="Replace this enrolment?"
        data-testid="bio-replace-modal"
      >
        <Stack>
          <Text size="sm">
            This employee already has an enrolled face. Replacing it overwrites
            the stored template, and the previous face will stop matching
            immediately.
          </Text>
          <Group justify="flex-end">
            <Button variant="subtle" onClick={() => setConfirmReplace(false)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              onClick={() => {
                setConfirmReplace(false);
                void doEnrol();
              }}
              data-testid="bio-replace-confirm"
            >
              Replace
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal
        opened={confirmRevokeModality !== null}
        onClose={() => setConfirmRevokeModality(null)}
        title="Revoke this enrolment?"
        data-testid="bio-revoke-modal"
      >
        <Stack>
          <Text size="sm">
            {confirmRevokeModality
              ? `The ${MODALITY_LABEL[confirmRevokeModality].toLowerCase()} template will stop being usable immediately. Consent stays on record, so the employee can be re-enrolled later without a new consent.`
              : ""}
          </Text>
          <Group justify="flex-end">
            <Button variant="subtle" onClick={() => setConfirmRevokeModality(null)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              onClick={() => {
                const m = confirmRevokeModality;
                setConfirmRevokeModality(null);
                if (m) void revokeOne(m);
              }}
              data-testid="bio-revoke-confirm"
            >
              Revoke
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal
        opened={confirmRevokeAll}
        onClose={() => setConfirmRevokeAll(false)}
        title="Withdraw consent?"
        data-testid="bio-withdraw-modal"
      >
        <Stack>
          <Text size="sm">
            This withdraws the employee's biometric consent and revokes every
            enrolment. The audit record is kept. The employee can still clock in
            with a PIN.
          </Text>
          <Group justify="flex-end">
            <Button variant="subtle" onClick={() => setConfirmRevokeAll(false)}>
              Cancel
            </Button>
            <Button
              color={colors.problem}
              onClick={() => {
                setConfirmRevokeAll(false);
                void revokeEverything();
              }}
              data-testid="bio-withdraw-confirm"
            >
              Withdraw
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Card>
  );
}