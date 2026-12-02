import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";

const certDir = new URL("./.cert/", import.meta.url);
const keyPath = new URL("key.pem", certDir);
const certPath = new URL("cert.pem", certDir);

// HTTPS only when a certificate is actually present.
//
// getUserMedia requires a secure context, so a phone on the LAN needs HTTPS --
// plain http:// on an IP address never prompts for camera permission and the
// browser refuses before the app runs.
//
// But the certificate is gitignored (it contains a private key), so an
// unconditional readFileSync makes a fresh clone, CI, or a colleague's machine
// fail to start the dev server with ENOENT. Falling back to HTTP keeps the
// project runnable anywhere; the camera simply will not work over the LAN
// without a certificate, which the app then reports honestly.
const hasCert = fs.existsSync(keyPath) && fs.existsSync(certPath);

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Listen on all interfaces so a phone on the same network can reach it.
    host: true,
    ...(hasCert
      ? {
          https: {
            key: fs.readFileSync(keyPath),
            cert: fs.readFileSync(certPath),
          },
        }
      : {}),
    allowedHosts: [
      ".trycloudflare.com",
      ".ngrok-free.app",
      ".ngrok-free.dev",
      ".ngrok.app",
      ".ngrok.io",
    ],
    proxy: {
      "/api": {
        // Loopback only: the tunnel or LAN carries 5173, and Vite forwards /api
        // to the backend over 127.0.0.1. The API is never exposed directly and
        // there is no CORS to configure.
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});