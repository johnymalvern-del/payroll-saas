/**
 * Face embedding via face-api.js.
 *
 * The model runs in the browser and produces a 128-float descriptor. Only the
 * descriptor is sent to the server — the image never leaves the device, which is
 * why policy section 1 has nothing to retain.
 *
 * Three changes matter for usability:
 *
 *   Downscale before detection. detectAllFaces on a raw 1080p video frame makes
 *   the detector resize a two-megapixel image on every attempt. Drawing the
 *   frame to a 320x240 canvas first cut a measured capture from ~60s to ~2s on
 *   a phone. The canvas is also what the landmarks and descriptor are computed
 *   from, so all three stages pay the smaller cost.
 *
 *   inputSize on the detector. TinyFaceDetectorOptions defaults to 416 internal
 *   pixels. Matching that to the canvas means no second resize inside the model.
 *
 *   Three frame average. A single descriptor carries sensor noise and a
 *   half-blink; averaging three reduces the variance without changing what is
 *   being compared. It costs ~240ms and is the cheapest accuracy win available.
 *
 * Guidance is a quality gate, not liveness. "Move closer" and "centre your face"
 * improve the descriptor. Nothing here detects a photograph — a printed image of
 * the enrolled employee still produces a matching descriptor.
 *
 * What this does NOT do: liveness. Documented rather than hidden.
 */
type FaceApi = typeof import("@vladmandic/face-api");

// Loaded on first use. A static import forces every page that renders the
// clock-in screen or the biometrics panel to download and parse the whole
// library before painting, even when the camera is never opened.
let _faceapi: FaceApi | null = null;

async function getFaceApi(): Promise<FaceApi> {
  if (!_faceapi) {
    _faceapi = await import("@vladmandic/face-api");
  }
  return _faceapi;
}

export const VENDOR = "face-embedding";
export const TEMPLATE_VERSION = "face-api-128-v1";
export const EMBEDDING_DIMS = 128;

const MODEL_BASE = "/models";

// Detection resolution. Large enough for a face to be recognisable, small enough
// that a phone camera frame is not the bottleneck.
const DETECT_WIDTH = 320;
const DETECT_HEIGHT = 240;

// Averaging: three frames, ~120ms apart, so a blink spoils at most one.
const AVERAGE_FRAMES = 3;
const FRAME_INTERVAL_MS = 120;

// Quality gate. Ratios are of the canvas width, so they do not change with the
// phone's camera resolution.
const MIN_FACE_RATIO = 0.18;
const MAX_FACE_RATIO = 0.8;
const CENTRE_TOLERANCE = 0.24;
// Mean luminance below this is too dark for a reliable descriptor.
const MIN_BRIGHTNESS = 55;

let loadPromise: Promise<void> | null = null;

/**
 * Load the three networks, once per page.
 *
 * Cached as a promise rather than a boolean so concurrent calls wait on the
 * same download instead of each starting their own.
 */
export function loadModels(): Promise<void> {
  if (loadPromise) return loadPromise;
  loadPromise = (async () => {
    const faceapi = await getFaceApi();
    await Promise.all([
      faceapi.nets.tinyFaceDetector.loadFromUri(MODEL_BASE),
      faceapi.nets.faceLandmark68Net.loadFromUri(MODEL_BASE),
      faceapi.nets.faceRecognitionNet.loadFromUri(MODEL_BASE),
    ]);
  })();
  // A failed load must not be cached forever, or a flaky network would break
  // the page until reload.
  loadPromise.catch(() => {
    loadPromise = null;
  });
  return loadPromise;
}

/** Why a descriptor could not be produced. */
export type CaptureFailure =
  | "no_face"
  | "multiple_faces"
  | "too_far"
  | "too_close"
  | "off_centre"
  | "too_dark"
  | "model_error";

export type CaptureResult =
  | { ok: true; descriptor: Float32Array }
  | { ok: false; reason: CaptureFailure };

function downscaledCanvas(video: HTMLVideoElement): HTMLCanvasElement | null {
  const w = video.videoWidth;
  const h = video.videoHeight;
  if (!w || !h) return null;

  const canvas = document.createElement("canvas");
  canvas.width = DETECT_WIDTH;
  canvas.height = DETECT_HEIGHT;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;

  ctx.drawImage(video, 0, 0, DETECT_WIDTH, DETECT_HEIGHT);
  return canvas;
}

/** Mean luminance 0-255 of a canvas. Used only to reject unusably dark frames. */
function meanLuminance(canvas: HTMLCanvasElement): number {
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return 255;
  const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
  let sum = 0;
  for (let i = 0; i < data.length; i += 4) {
    sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
  }
  return sum / (data.length / 4);
}

/** Element-wise mean of descriptors of equal length. */
function averageDescriptors(vectors: Float32Array[]): Float32Array {
  if (vectors.length === 1) return vectors[0];
  const out = new Float32Array(vectors[0].length);
  for (const v of vectors) {
    for (let i = 0; i < out.length; i++) out[i] += v[i];
  }
  for (let i = 0; i < out.length; i++) out[i] /= vectors.length;
  return out;
}

/**
 * Detect one face, check it is usable, and compute an averaged descriptor.
 *
 * Returns a result rather than throwing: "no face in frame" is a normal state
 * while an employee positions themselves, not an error.
 */
export async function captureEmbedding(
  video: HTMLVideoElement,
): Promise<CaptureResult> {
  try {
    await loadModels();
    const faceapi = await getFaceApi();

    const canvas = downscaledCanvas(video);
    if (!canvas) return { ok: false, reason: "no_face" };

    const options = new faceapi.TinyFaceDetectorOptions({
      inputSize: DETECT_WIDTH,
      scoreThreshold: 0.4,
    });

    const first = await faceapi
      .detectAllFaces(canvas, options)
      .withFaceLandmarks()
      .withFaceDescriptors();

    if (first.length === 0) return { ok: false, reason: "no_face" };
    if (first.length > 1) return { ok: false, reason: "multiple_faces" };

    const box = first[0].detection.box;
    const widthRatio = box.width / canvas.width;

    if (widthRatio < MIN_FACE_RATIO) return { ok: false, reason: "too_far" };
    if (widthRatio > MAX_FACE_RATIO) return { ok: false, reason: "too_close" };

    const cx = (box.x + box.width / 2) / canvas.width;
    const cy = (box.y + box.height / 2) / canvas.height;
    if (
      Math.abs(cx - 0.5) > CENTRE_TOLERANCE ||
      Math.abs(cy - 0.5) > CENTRE_TOLERANCE
    ) {
      return { ok: false, reason: "off_centre" };
    }

    if (meanLuminance(canvas) < MIN_BRIGHTNESS) {
      return { ok: false, reason: "too_dark" };
    }

    const collected: Float32Array[] = [first[0].descriptor];

    for (let i = 1; i < AVERAGE_FRAMES; i++) {
      await new Promise((resolve) => setTimeout(resolve, FRAME_INTERVAL_MS));
      const next = downscaledCanvas(video);
      if (!next) break;
      const more = await faceapi
        .detectAllFaces(next, options)
        .withFaceLandmarks()
        .withFaceDescriptors();
      // Only average frames with exactly one face. A frame where someone
      // walked past is not evidence about the employee's face.
      if (more.length === 1) collected.push(more[0].descriptor);
    }

    return { ok: true, descriptor: averageDescriptors(collected) };
  } catch {
    return { ok: false, reason: "model_error" };
  }
}

/**
 * Float32Array to base64 for JSON transport, little-endian.
 *
 * A Float32Array's buffer is platform-endian. The server unpacks "<128f", so on
 * a big-endian host this would produce garbage scores rather than an error.
 * Writing through a DataView makes the contract explicit instead of relying on
 * that no current browser is big-endian.
 */
export function embeddingToBase64(descriptor: Float32Array): string {
  const view = new DataView(new ArrayBuffer(descriptor.length * 4));
  for (let i = 0; i < descriptor.length; i++) {
    view.setFloat32(i * 4, descriptor[i], true);
  }
  const bytes = new Uint8Array(view.buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

export function embeddingByteLength(): number {
  return EMBEDDING_DIMS * 4;
}