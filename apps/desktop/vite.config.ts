/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { signalsmithWorklet } from "./signalsmithWorklet.ts";

// Tauri expects a fixed dev port and must not be hidden by Vite's screen clearing.
export default defineConfig({
  plugins: [react(), tailwindcss(), signalsmithWorklet()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
  },
  envPrefix: ["VITE_", "TAURI_ENV_"],
  build: {
    target: "es2022",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
