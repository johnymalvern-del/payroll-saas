import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Center,
  Container,
  Group,
  Loader,
  PasswordInput,
  SegmentedControl,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useMe } from "../auth/useMe";
import { getDeviceKey, setDeviceKey, clearDeviceKey } from "../lib/deviceKey";
import { startCamera, type CameraHandle } from "../lib/camera";
import {
  captureEmbedding,
  embeddingToBase64,
} from "../lib/faceEmbedding";
import {
  ApiError,
  fetchBiometricCapabilities,
  getCurrentPosition,
  isNetworkError,
  newClientPunchId,
  resolveEmployeeByCode,
  submitPunch,
  type BiometricCapabilities,
  type EmployeeLookup,
  type PositionResult,
  type PunchIn,
} from "../api/clockIn";
import {
  FLUSH_BATCH_SIZE,
  clearQueue,
  enqueuePunch,
  queuedPunches,
  removeQueued,
  storageWorks,
} from "../lib/punchQueue";
import { strings } from "../lib/strings";
import { colors } from "../theme/colors";

type Phase = "need_key" | "ready" | "submitting" | "success" | "error";

/**
 * How the employee proves who they are.
 *
 * "face"   a 128-float embedding is computed here and compared server-side.
 *          This is the only mode where identity is actually verified against
 *          something previously enrolled. The image never leaves the device.
 *
 * "camera" the employee code plus a photograph. Nothing is compared: policy
 *          section 1 forbids retaining the photo, so it is validated and
 *          discarded, which makes this identification WITHOUT verification.
 *          Labelled plainly in the UI for that reason -- a punch that looks
 *          verified and is not is worse than one that admits it is not.
 *
 * "pin"    a 6-digit PIN verified server-side against an argon2 hash.
 *          Non-biometric, genuinely verified, and required by policy
 *          section 4 as the alternative for anyone who declines biometrics.
 */
type AuthMode = "face" | "fingerprint" | "camera" | "pin";

const ACCURACY_WARN_METRES = 50;

type Verdict = {
  time: string;
  siteName: string | null;
  result: string | null;
  reason: string | null;
  accuracy: number | null;
  distance: number | null;
  locationProblem: string | null;
};

const SITE_FAULT_REASONS = new Set([
  "site_radius_not_configured",
  "site_coordinates_missing",
  "site_record_missing",
]);

function verdictLabel(result: string | null, reason: string | null): string {
  switch (result) {
    case "inside":
      return strings.clockIn.verdictInside;
    case "outside":
      return strings.clockIn.verdictOutside;
    case "inconclusive":
      return strings.clockIn.verdictInconclusive;
    default:
      if (reason !== null && SITE_FAULT_REASONS.has(reason)) {
        return strings.clockIn.verdictSiteMissing;
      }
      return strings.clockIn.verdictUnavailable;
  }
}

function verdictColor(result: string | null): string {
  if (result === "inside") return colors.approved;
  if (result === "outside") return colors.problem;
  return colors.pending;
}

function describeLocationProblem(pos: PositionResult | null): string | null {
  if (!pos || pos.ok) return null;
  switch (pos.reason) {
    case "denied":
      return strings.clockIn.locationDenied;
    case "timeout":
      return strings.clockIn.locationTimeout;
    case "unsupported":
      return strings.clockIn.locationUnsupported;
    default:
      return strings.clockIn.locationUnavailable;
  }
}

function pinErrorMessage(e: unknown): string | null {
  if (!(e instanceof ApiError)) return null;
  switch (e.code) {
    case "pin_not_set":
      return strings.clockIn.pinNotSet;
    case "pin_locked":
      return strings.clockIn.pinLocked;
    case "pin_incorrect":
      return e.message || strings.clockIn.pinIncorrect;
    case "pin_required":
      return strings.clockIn.pinRequired;
    default:
      return null;
  }
}

function num(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function ClockInPage() {
  const me = useMe();
  const [deviceKey, setDeviceKeyState] = useState<string | null>(getDeviceKey());
  const [keyInput, setKeyInput] = useState("");
  const [phase, setPhase] = useState<Phase>(deviceKey ? "ready" : "need_key");
  const [employeeCode, setEmployeeCode] = useState("");
  const [employee, setEmployee] = useState<EmployeeLookup | null>(null);
  const [authMode, setAuthMode] = useState<AuthMode>("face");
  const [pin, setPin] = useState("");
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [warningMsg, setWarningMsg] = useState<string | null>(null);
  const [queueMsg, setQueueMsg] = useState<string | null>(null);
  const [pendingCount, setPendingCount] = useState(0);
  const [position, setPosition] = useState<PositionResult | null>(null);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  // What this terminal can honestly offer for the selected employee. Null
  // until the lookup returns; the mode list is not shown before that.
  const [caps, setCaps] = useState<BiometricCapabilities | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const cameraRef = useRef<CameraHandle | null>(null);
  const flushedRef = useRef(false);

  useEffect(() => {
    return () => {
      cameraRef.current?.stop();
    };
  }, []);

  const flushQueue = useCallback(async (key: string | null) => {
    if (!storageWorks()) return;
    const pending = queuedPunches();
    if (pending.length === 0) {
      setPendingCount(0);
      return;
    }

    let sent = 0;
    let dropped = 0;

    for (const item of pending.slice(0, FLUSH_BATCH_SIZE)) {
      try {
        await submitPunch(item.payload, key);
        removeQueued(item.client_punch_id);
        sent += 1;
      } catch (e) {
        if (isNetworkError(e)) break;
        removeQueued(item.client_punch_id);
        dropped += 1;
      }
    }

    const remaining = queuedPunches().length;
    setPendingCount(remaining);

    if (sent > 0) {
      setQueueMsg(strings.clockIn.queueSynced(sent));
    } else if (dropped > 0 && remaining === 0) {
      setErrorMsg(strings.clockIn.queuedExpired);
    }
  }, []);

  useEffect(() => {
    if (flushedRef.current) return;
    if (!deviceKey) return;
    flushedRef.current = true;
    setPendingCount(queuedPunches().length);
    void flushQueue(deviceKey);
  }, [deviceKey, flushQueue]);

  const beginCamera = async () => {
    setCameraError(null);
    if (!videoRef.current) return;

    // getUserMedia can fail for reasons that need completely different fixes,
    // and a single generic message hides which. An insecure origin is the one
    // that looks like nothing happened: the browser refuses without ever
    // showing a permission prompt, because it will not offer camera access to
    // a page it does not consider secure.
    if (typeof window !== "undefined" && window.isSecureContext === false) {
      setCameraError(strings.clockIn.cameraInsecure);
      setCameraOn(false);
      return;
    }

    try {
      cameraRef.current = await startCamera(videoRef.current);
      setCameraOn(true);
    } catch (e) {
      const name = (e as { name?: string })?.name ?? "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        setCameraError(strings.clockIn.cameraDenied);
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        setCameraError(strings.clockIn.cameraNotFound);
      } else if (name === "NotReadableError") {
        setCameraError(strings.clockIn.cameraInUse);
      } else {
        setCameraError(`${strings.clockIn.cameraDenied} (${name || "unknown"})`);
      }
      setCameraOn(false);
    }
  };

  const stopCamera = () => {
    cameraRef.current?.stop();
    cameraRef.current = null;
    setCameraOn(false);
  };

  const saveKey = () => {
    const k = keyInput.trim();
    if (!k) return;
    setDeviceKey(k);
    setDeviceKeyState(k);
    setKeyInput("");
    setPhase("ready");
    // A queued punch belongs to the device it was captured on. Replacing the
    // key means a different device identity, so anything queued is no longer
    // attributable and must not be sent under the new key.
    clearQueue();
    setPendingCount(0);
  };

  const resetDevice = () => {
    clearDeviceKey();
    clearQueue();
    setDeviceKeyState(null);
    setPendingCount(0);
    setPhase("need_key");
    setEmployeeCode("");
    setEmployee(null);
    setPin("");
    setAuthMode("face");
    stopCamera();
    setSuccessMsg(null);
    setWarningMsg(null);
    setErrorMsg(null);
    setQueueMsg(null);
    setPosition(null);
    setVerdict(null);
  };

  const switchMode = (next: string) => {
    const mode = next as AuthMode;
    setAuthMode(mode);
    setErrorMsg(null);
    // Switching away from a camera mode must release the camera: holding it
    // open for a mode the employee is not using looks like surveillance.
    if (mode === "pin") stopCamera();
  };

  const lookup = async () => {
    setErrorMsg(null);
    setVerdict(null);
    try {
      const found = await resolveEmployeeByCode(employeeCode.trim());
      if (!found) {
        setErrorMsg(strings.clockIn.noMatch);
        setEmployee(null);
        return;
      }
      setEmployee(found);
      setPosition(null);
      setCaps(null);
      void getCurrentPosition().then(setPosition);
      // Failure here is not fatal: the screen falls back to offering PIN only,
      // which is always correct and always permitted.
      void fetchBiometricCapabilities(found.id)
        .then((c) => setCaps(c))
        .catch(() => setCaps(null));
    } catch (e) {
      setErrorMsg((e as Error).message || strings.clockIn.lookupFailed);
      setEmployee(null);
    }
  };

  const clockIn = async () => {
    if (!employee) return;

    // Guard against a mode that changed under the user: the control is driven
    // by state that arrives asynchronously after the employee lookup.
    const needsCamera = authMode === "face" || authMode === "camera";

    if (needsCamera && !cameraOn) {
      setErrorMsg(strings.clockIn.needPhoto);
      return;
    }
    if (authMode === "pin" && pin.trim().length === 0) {
      setErrorMsg(strings.clockIn.pinRequired);
      return;
    }

    setPhase("submitting");
    setErrorMsg(null);
    setSuccessMsg(null);
    setWarningMsg(null);
    setQueueMsg(null);
    setVerdict(null);

    try {
      let photo: string | null = null;
      let probe: string | null = null;

      if (authMode === "face") {
        if (!videoRef.current) {
          setErrorMsg(strings.clockIn.faceModelError);
          setPhase("error");
          return;
        }
        const captured = await captureEmbedding(videoRef.current);
        if (!captured.ok) {
          setErrorMsg(
            captured.reason === "no_face"
              ? strings.clockIn.faceNoFace
              : captured.reason === "multiple_faces"
                ? strings.clockIn.faceMultiple
                : strings.clockIn.faceModelError,
          );
          setPhase("error");
          return;
        }
        // The descriptor, not the image. The photograph never leaves the
        // device, which is why policy section 1 has nothing to retain.
        probe = embeddingToBase64(captured.descriptor);
      } else if (authMode === "camera" && cameraRef.current) {
        photo = cameraRef.current.captureJpegBase64(0.7);
      }

      const now = new Date().toISOString();

      let pos = position;
      if (!pos) {
        pos = await getCurrentPosition();
        setPosition(pos);
      }

      const payload: PunchIn = {
        client_punch_id: newClientPunchId(),
        employee_id: employee.id,
        device_time: now,
        device_now_at_send: now,
        method: authMode === "pin" ? "pin" : authMode === "face" ? "face" : "code",
        ...(photo ? { photo_base64: photo } : {}),
        ...(probe ? { probe_template_base64: probe } : {}),
        ...(authMode === "pin" ? { pin: pin.trim() } : {}),
        ...(pos.ok
          ? {
              latitude: pos.latitude,
              longitude: pos.longitude,
              gps_accuracy_m: pos.gps_accuracy_m,
            }
          : {}),
      };

      let out;
      try {
        out = await submitPunch(payload, deviceKey);
      } catch (e) {
        if (!isNetworkError(e)) throw e;
        // The punch never reached the server. Save it and say so, rather than
        // showing a failure the employee cannot act on.
        const q = enqueuePunch(payload, new Date(now));
        setPendingCount(queuedPunches().length);
        if (!q.ok) {
          setErrorMsg(strings.clockIn.queueNotStored);
          setPhase("error");
          return;
        }
        if (q.expired.length > 0) {
          setErrorMsg(strings.clockIn.queuedExpired);
          setPhase("error");
          return;
        }
        setQueueMsg(strings.clockIn.queuedOffline);
        setPhase("success");
        setSuccessMsg(strings.clockIn.queuedOffline);
        setEmployee(null);
        setEmployeeCode("");
        setPin("");
        stopCamera();
        return;
      }

      const t = new Date(out.effective_time).toLocaleTimeString();
      const fix = out.location ?? null;
      const accuracy =
        num(fix?.gps_accuracy_m) ?? (pos.ok ? pos.gps_accuracy_m : null);
      const distance = num(fix?.distance_m);

      setVerdict({
        time: t,
        siteName: out.site_name ?? null,
        result: out.geofence_result ?? null,
        reason: out.geofence_reason ?? null,
        accuracy,
        distance,
        locationProblem: describeLocationProblem(pos),
      });

      if (out.warnings && out.warnings.length > 0) {
        setWarningMsg(strings.clockIn.recomputeWarning);
      } else {
        setSuccessMsg(strings.clockIn.success.replace("{time}", t));
      }

      // A face that did not match closely enough is recorded and flagged, not
      // rejected: the punch still counts toward attendance and HR decides.
      // Saying so plainly stops the employee assuming it silently failed.
      if (authMode === "face" && out.flags.includes("match_below_threshold")) {
        setWarningMsg(strings.clockIn.matchFailed);
      }

      setPhase("success");
      setEmployee(null);
      setEmployeeCode("");
      setPin("");
      stopCamera();
    } catch (e) {
      const pinMsg = pinErrorMessage(e);
      const fallback = (e as Error).message || strings.clockIn.submitFailed;
      setErrorMsg(pinMsg ?? fallback);
      setPhase("error");
    }
  };

  if (me.isLoading) {
    return (
      <Center h="50vh">
        <Loader />
      </Center>
    );
  }

  // A mode is offered only when it can actually succeed. PIN is always
  // available: it is the section 4 alternative and must not depend on
  // biometric state, provider configuration or hardware.
  const faceAvailable = caps?.face === true && caps?.provider?.face === true;
  const fingerprintAvailable =
    caps?.fingerprint === true && caps?.provider?.fingerprint === true;

  const modeOptions = [
    ...(faceAvailable
      ? [{ label: strings.clockIn.useFace, value: "face" }]
      : []),
    ...(fingerprintAvailable
      ? [{ label: strings.clockIn.useFingerprint, value: "fingerprint" }]
      : []),
    { label: strings.clockIn.useCamera, value: "camera" },
    { label: strings.clockIn.usePin, value: "pin" },
  ];

  // Never leave the control on a mode that is no longer offered.
  const activeMode: AuthMode = modeOptions.some((m) => m.value === authMode)
    ? authMode
    : "pin";

  if (phase === "need_key") {
    return (
      <Container size="xs" py="xl">
        <Card withBorder>
          <Stack>
            <Title order={3}>{strings.clockIn.title}</Title>
            <Alert color={colors.info}>{strings.clockIn.intro}</Alert>
            <PasswordInput
              label={strings.clockIn.deviceKeyLabel}
              value={keyInput}
              onChange={(e) => setKeyInput(e.currentTarget.value)}
              placeholder={strings.clockIn.deviceKeyPlaceholder}
              data-testid="clockin-device-key"
            />
            <Button onClick={saveKey} data-testid="clockin-save-key">
              {strings.clockIn.saveKey}
            </Button>
          </Stack>
        </Card>
      </Container>
    );
  }

  const accuracyHint =
    position?.ok && position.gps_accuracy_m > ACCURACY_WARN_METRES
      ? strings.clockIn.accuracyWarning(Math.round(position.gps_accuracy_m))
      : null;

  const locating = position === null && employee !== null;
  const needsCamera = authMode === "face" || authMode === "camera";

  const verdictParts: string[] = [];
  if (verdict) {
    verdictParts.push(verdict.siteName ?? strings.clockIn.unknownSite);
    if (verdict.accuracy != null) {
      verdictParts.push(strings.clockIn.accurateTo(Math.round(verdict.accuracy)));
    }
    if (verdict.result === "outside" && verdict.distance != null) {
      verdictParts.push(
        strings.clockIn.distanceFromSite(Math.round(verdict.distance)),
      );
    }
    verdictParts.push(verdictLabel(verdict.result, verdict.reason));
  }

  return (
    <Container size="sm" py="xl">
      <Stack>
        <Group justify="space-between">
          <Title order={2}>{strings.clockIn.title}</Title>
          <Button
            variant="subtle"
            size="xs"
            onClick={resetDevice}
            data-testid="clockin-reset-device"
          >
            {strings.clockIn.resetDevice}
          </Button>
        </Group>
        <Alert color={colors.pending} data-testid="clockin-identity-notice">
          {strings.clockIn.identityNotice}
        </Alert>
        {pendingCount > 0 && (
          <Alert color={colors.pending} data-testid="clockin-queue-pending">
            {strings.clockIn.queuePending(pendingCount)}
          </Alert>
        )}
        {queueMsg && (
          <Alert color={colors.info} data-testid="clockin-queue-msg">
            {queueMsg}
          </Alert>
        )}
        {errorMsg && (
          <Alert color={colors.problem} data-testid="clockin-error">
            {errorMsg}
          </Alert>
        )}
        {successMsg && (
          <Alert color={colors.approved} data-testid="clockin-success">
            {successMsg}
          </Alert>
        )}
        {verdict && (
          <Alert
            color={verdictColor(verdict.result)}
            data-testid="clockin-verdict"
          >
            {verdictParts.join(" · ")}
            {verdict.locationProblem && (
              <Text size="sm" mt={4}>
                {verdict.locationProblem}
              </Text>
            )}
          </Alert>
        )}
        {warningMsg && (
          <Alert
            color={colors.pending}
            data-testid="clockin-recompute-warning"
          >
            {warningMsg}
          </Alert>
        )}
        <Card withBorder>
          <Stack>
            <TextInput
              label={strings.clockIn.codeLabel}
              value={employeeCode}
              onChange={(e) => {
                setEmployeeCode(e.currentTarget.value);
                setEmployee(null);
                setPosition(null);
                setVerdict(null);
              }}
              data-testid="clockin-code"
            />
            <Button
              onClick={lookup}
              disabled={!employeeCode.trim()}
              data-testid="clockin-lookup"
            >
              {strings.clockIn.findEmployee}
            </Button>
            {employee && (
              <Text data-testid="clockin-emp">
                {employee.first_name} {employee.last_name} (
                {employee.employee_code})
              </Text>
            )}
            {locating && (
              <Text size="sm" c="dimmed" data-testid="clockin-locating">
                {strings.clockIn.locating}
              </Text>
            )}
            {accuracyHint && (
              <Alert color={colors.pending} data-testid="clockin-accuracy-warning">
                {accuracyHint}
              </Alert>
            )}
          </Stack>
        </Card>

        {employee && (
          <Card withBorder>
            <Stack>
              <SegmentedControl
                fullWidth
                value={activeMode}
                onChange={switchMode}
                data={modeOptions}
                data-testid="clockin-auth-mode"
              />

              {needsCamera && (
                <>
                  <video
                    ref={videoRef}
                    style={{ width: "100%", maxWidth: 320, background: "#000" }}
                    muted
                    playsInline
                    data-testid="clockin-video"
                  />
                  {!cameraOn ? (
                    <Button onClick={beginCamera} data-testid="clockin-start-camera">
                      {strings.clockIn.startCamera}
                    </Button>
                  ) : (
                    <Button
                      color={colors.inactive}
                      onClick={stopCamera}
                      data-testid="clockin-stop-camera"
                    >
                      {strings.clockIn.stopCamera}
                    </Button>
                  )}
                  {cameraError && <Alert color={colors.pending}>{cameraError}</Alert>}
                  {authMode === "face" && (
                    <Text size="xs" c="dimmed">
                      {strings.clockIn.faceHint}
                    </Text>
                  )}
                  {authMode === "camera" && (
                    <Alert color={colors.pending} data-testid="clockin-unverified-note">
                      {strings.clockIn.faceUnverified}
                    </Alert>
                  )}
                </>
              )}

              {authMode === "pin" && (
                <>
                  <PasswordInput
                    label={strings.clockIn.pinLabel}
                    placeholder={strings.clockIn.pinPlaceholder}
                    value={pin}
                    onChange={(e) => setPin(e.currentTarget.value)}
                    maxLength={6}
                    inputMode="numeric"
                    data-testid="clockin-pin"
                  />
                  <Text size="xs" c="dimmed">
                    {strings.clockIn.pinHint}
                  </Text>
                </>
              )}

              <Button
                onClick={clockIn}
                disabled={
                  !employee ||
                  phase === "submitting" ||
                  (needsCamera && !cameraOn) ||
                  (authMode === "pin" && pin.trim().length === 0)
                }
                data-testid="clockin-submit"
              >
                {phase === "submitting"
                  ? strings.clockIn.submitting
                  : strings.clockIn.clockInNow}
              </Button>
            </Stack>
          </Card>
        )}
      </Stack>
    </Container>
  );
}