import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = process.env.TRIPTYCH_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  cacheDir: process.env.TRIPTYCH_VITE_CACHE ?? "node_modules/.vite",
  server: {
    host: process.env.TRIPTYCH_VITE_HOST ?? "127.0.0.1",
    port: Number(process.env.TRIPTYCH_VITE_PORT ?? 5173),
    strictPort: true,
    proxy: { "/api": { target: api, changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
