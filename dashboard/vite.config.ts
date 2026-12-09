/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Port 5174, so the dashboard runs next to the Knovia Cart chat UI on 5173 (the one the
// runner drives with Playwright). No API proxy yet: the dashboard only simulates runs.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5174, strictPort: true },
  preview: { port: 4174 },
  test: { environment: "node" },
});
