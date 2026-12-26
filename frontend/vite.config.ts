import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const target = "http://localhost:8480";
export default defineConfig({
  plugins: [react()],
  worker: { format: "es" },
  build: { chunkSizeWarningLimit: 1500 },
  server: { proxy: { "/api": target, "/pdfjs": target, "/map": { target, bypass: (r) => (r.url?.startsWith("/map/") ? undefined : r.url) } } },
});
