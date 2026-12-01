import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: true,
    // getUserMedia requires a secure context. Plain http:// on a LAN IP is not
    // one, so the browser refuses the camera before the app runs -- with no
    // permission prompt at all, which reads as "the app is broken".
    //
    // Self-signed: the browser warns once, then treats the page as secure. The
    // certificate names the IP in subjectAltName because browsers ignore CN.
    https: {
      key: fs.readFileSync(".cert/key.pem"),
      cert: fs.readFileSync(".cert/cert.pem"),
    },
    allowedHosts: [
      ".trycloudflare.com",
      ".ngrok-free.app",
      ".ngrok-free.dev",
      ".ngrok.app",
      ".ngrok.io",
    ],
    proxy: {
      "/api": {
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