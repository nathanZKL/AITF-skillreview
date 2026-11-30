/// <reference types="vitest/config" />
import { defineConfig } from "vite";

const backend = "http://localhost:8000";

export default defineConfig({
  server: {
    proxy: {
      "/api": backend,
      "/admin": backend,
    },
  },
  build: {
    rolldownOptions: {
      // react-router ships "use client"; harmless in a client-only SPA.
      onLog(level, log, defaultHandler) {
        if (log.code !== "MODULE_LEVEL_DIRECTIVE") defaultHandler(level, log);
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
  },
});
