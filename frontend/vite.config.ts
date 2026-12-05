import { defineConfig } from "vite";

export default defineConfig({
  css: { postcss: { plugins: [] } },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
});
