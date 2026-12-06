import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: false,
  },
  envPrefix: ["VITE_"],
  build: {
    // The desktop shell renders this build in the operating system's own
    // webview: WebView2 (Chromium) on Windows, WKWebView on macOS and
    // WebKitGTK on Linux. The target keeps the output inside the feature set
    // all three engines share.
    target: ["es2020", "safari15"],
    minify: process.env.VYDRILL_DEBUG ? false : true,
    sourcemap: !!process.env.VYDRILL_DEBUG,
    // The YouTube application is compiled into its own directory so the
    // full application's bundle stays exactly as it was built.
    outDir: process.env.VYDRILL_MODERN_OUT_DIR || "dist",
    emptyOutDir: true,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    // Only TypeScript sources are tests. Naming the extensions explicitly
    // stops a stray compiled `.js` file from being collected as a second
    // copy of a test, which would silently double the test count.
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
