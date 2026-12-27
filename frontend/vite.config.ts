import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { early, packed } from "./plugins.js";

// In dev, Vite serves the app and forwards API calls to uvicorn on :8000.
// In production FastAPI serves frontend/dist itself, so no proxy is involved.
// API_PROXY names another uvicorn, for when :8000 is taken:
//   API_PROXY=http://localhost:8010 npm run dev -- --port 5180
export default defineConfig(({ mode }) => {
  // An empty prefix reads every variable, the shell's included, not only VITE_ ones.
  const env = loadEnv(mode, ".", "");
  const API = env.API_PROXY || "http://localhost:8000";
  return {
    plugins: [react(), early(env.VITE_API_BASE ?? ""), packed()],
    server: {
      proxy: {
        // changeOrigin is off so uvicorn sees the Host the browser used. The
        // gate (app/auth.py) sends every other hostname to PUBLIC_URL, which
        // in a local run with the gate on is this server
        // (PUBLIC_URL=http://localhost:5173), so rewriting it would send the
        // browser round in a circle.
        "/api": { target: API, changeOrigin: false },
        "/healthz": { target: API, changeOrigin: false },
        // The password page and the sign-in routes, for that gated run.
        "/password": { target: API, changeOrigin: false },
        "/auth": { target: API, changeOrigin: false },
      },
    },
    build: {
      outDir: "dist",
      emptyOutDir: true,
      // The map alone is a megabyte, in a file of its own that the list does not wait for.
      chunkSizeWarningLimit: 1200,
    },
  };
});
