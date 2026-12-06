import { defineConfig } from "vitest/config";
import { transformAsync } from "@babel/core";
import presetEnv from "@babel/preset-env";
import legacy from "@vitejs/plugin-legacy";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { rename } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath, URL } from "node:url";

import { legacyCssPlugin } from "./build/legacy-css.ts";
import { removeLegacyCrossOriginAttributes } from "./build/legacy-html.ts";

/**
 * Production build for Android's built-in Chromium 37 WebView.
 *
 * This is a separate output rather than a second copy of the modern bundle:
 * the old renderer cannot execute ES modules, CSS cascade layers or custom
 * properties, so both the JavaScript and the stylesheet need a genuinely
 * different build.
 */
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    legacy({
      targets: ["chrome >= 37"],
      renderModernChunks: false,
      polyfills: true,
      additionalLegacyPolyfills: [
        "core-js/proposals/global-this",
        "url-search-params-polyfill",
      ],
    }),
    {
      name: "vydrill-legacy-credentials",
      enforce: "post",
      transformIndexHtml(html) {
        // Chromium 37 omits cookies from same-origin `crossorigin` assets.
        // The bridge's static assets require its private session cookie, so
        // leaving plugin-legacy's attribute in place produces a blank page.
        return removeLegacyCrossOriginAttributes(html);
      },
    },
    {
      name: "vydrill-legacy-chunk-syntax",
      enforce: "post",
      async generateBundle(_options, bundle) {
        // plugin-legacy creates its polyfill chunk in a nested Vite build and
        // emits it after the normal renderChunk pass. Its ES2015 minifier can
        // also reintroduce template literals into an already-transpiled
        // application chunk. Transform every legacy chunk once more so
        // Chromium 37 never receives syntax introduced after its release.
        for (const output of Object.values(bundle)) {
          if (output.type !== "chunk" || !output.fileName.includes("legacy")) {
            continue;
          }
          const transformed = await transformAsync(output.code, {
            babelrc: false,
            configFile: false,
            sourceType: "script",
            compact: true,
            presets: [
              [
                presetEnv,
                {
                  targets: { chrome: "37" },
                  modules: false,
                  bugfixes: true,
                  // Babel's typeof-Symbol helper caches its first result.
                  // Core-JS must be able to observe that Symbol is absent
                  // before it installs the polyfill, so preserve raw typeof
                  // expressions in this bundle.
                  exclude: ["transform-typeof-symbol"],
                },
              ],
            ],
          });
          if (transformed?.code) output.code = transformed.code;
        }
      },
      async writeBundle(options) {
        // The bridge serves this page as ``legacy/index.html``. Vite names
        // the HTML asset after its source file, so normalize that final name
        // after plugin-legacy has finished recognizing the legacy entry.
        if (!options.dir) return;
        await rename(
          resolve(options.dir, "legacy.html"),
          resolve(options.dir, "index.html"),
        );
      },
    },
  ],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  clearScreen: false,
  base: "/legacy/",
  css: {
    postcss: {
      plugins: [legacyCssPlugin()],
    },
  },
  build: {
    minify: process.env.VYDRILL_DEBUG ? false : true,
    // Lightning CSS adds modern @supports/color fallbacks after the
    // compatibility PostCSS pass. Chromium 37 ignores those blocks, so the
    // compatibility stylesheet is deliberately left unminified.
    cssMinify: false,
    sourcemap: !!process.env.VYDRILL_DEBUG,
    // The YouTube application is compiled into its own directory so the
    // full application's legacy bundle stays exactly as it was built.
    outDir: process.env.VYDRILL_LEGACY_OUT_DIR || "dist-legacy",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        // The -legacy suffix lets plugin-legacy recognize this HTML entry
        // and emit its SystemJS/ES5 application chunk.
        "index-legacy": fileURLToPath(new URL("./legacy.html", import.meta.url)),
      },
    },
  },
});
