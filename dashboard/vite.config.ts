/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run build` writes dist/, which the server (python -m server, port 5050) serves.
// `npm run dev` (port 5174, next to the chat UI on 5173) is for working on the dashboard:
// it sends /api and /files to that server.
const SERVER = "http://127.0.0.1:5050";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5174, strictPort: true, proxy: { "/api": SERVER, "/files": SERVER } },
  preview: { port: 4174 },
  test: { environment: "node" },
});
