import postcss from "postcss";
import { describe, expect, it } from "vitest";

import { legacyCssPlugin } from "../build/legacy-css";

describe("the Chromium 37 stylesheet", () => {
  it("rewrites modern CSS into syntax the old WebView can apply", async () => {
    const result = await postcss([legacyCssPlugin()]).process(
      [
        ":root { --card-color: #6355d9; }",
        "@layer utilities {",
        "  .card { color: var(--card-color); height: 55dvh; aspect-ratio: 16 / 9; }",
        "  .header { position: sticky; text-wrap: wrap; backdrop-filter: blur(8px); }",
        "}",
        "@container (width >= 42rem) { .wide { display: grid; } }",
        "@media (hover: hover) { @supports (color: color-mix(in lab, red, red)) { .nested { color: red; } } }",
      ].join("\n"),
      { from: undefined },
    );

    expect(result.css).not.toContain("@container");
    expect(result.css).not.toContain("@layer");
    expect(result.css).not.toContain("@supports");
    expect(result.css).not.toContain("dvh");
    expect(result.css).not.toContain("aspect-ratio");
    expect(result.css).not.toContain("text-wrap");
    expect(result.css).not.toContain("backdrop-filter");
    expect(result.css).not.toContain("var(");
    expect(result.css).toContain("@media (min-width: 42rem)");
    expect(result.css).toContain("height: 55vh");
    expect(result.css).toContain("color: #6355d9");
    expect(result.css).toContain("position: static");
  });

  it("turns a grid into a flex layout the old WebView can apply", async () => {
    const result = await postcss([legacyCssPlugin()]).process(
      [
        ".grid { display: grid; }",
        ".grid-cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }",
        ".grid-cols-2 { grid-template-columns: minmax(0, 1.65fr) minmax(13rem, 0.85fr); }",
      ].join("\n"),
      { from: undefined },
    );

    // Chromium 37 knows no grid at all.
    expect(result.css).not.toContain("display: grid");
    expect(result.css).not.toContain("grid-template-columns");
    expect(result.css).toContain("display: flex");
    expect(result.css).toContain("flex-wrap: wrap");

    // Three equal columns become three equal shares of the row.
    expect(result.css).toContain(".grid-cols-3 > *");
    expect(result.css).toContain("flex: 0 1 33.333%");

    // Two different columns become two different children.
    expect(result.css).toContain(".grid-cols-2 > *:nth-child(1)");
    expect(result.css).toContain(".grid-cols-2 > *:nth-child(2)");
    expect(result.css).toContain("flex: 1.65 1 0");
    expect(result.css).toContain("flex: 0.85 1 13rem");
  });

  it("writes the flexbox gap as margins", async () => {
    const result = await postcss([legacyCssPlugin()]).process(
      [".gap-2 { gap: calc(0.25rem * 2); }"].join("\n"),
      { from: undefined },
    );

    // Chromium 37 ignores the gap property entirely.
    expect(result.css).not.toContain("gap:");
    expect(result.css).toContain(".gap-2 > * + *");
    expect(result.css).toContain("margin-left: 0.5rem");
    expect(result.css).toContain("margin-top: 0.5rem");

    // A column container spaces downwards, a row container sideways.
    expect(result.css).toContain(".gap-2.flex-col > * + *");
    expect(result.css).toContain(".gap-2.flex:not(.flex-col) > * + *");
  });

  it("evaluates the arithmetic inside a calc", async () => {
    const result = await postcss([legacyCssPlugin()]).process(
      [
        ":root { --spacing: 0.25rem; }",
        ".p-3 { padding: calc(var(--spacing) * 3); }",
        ".w-half { width: calc(100% / 2); }",
      ].join("\n"),
      { from: undefined },
    );

    expect(result.css).toContain("padding: 0.75rem");
    expect(result.css).toContain("width: 50%");
    expect(result.css).not.toContain("calc(");
  });
});
