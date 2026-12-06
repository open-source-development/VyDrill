import { describe, expect, it } from "vitest";

import { removeLegacyCrossOriginAttributes } from "../build/legacy-html";

describe("legacy HTML credential handling", () => {
  it("removes boolean and valued crossorigin attributes", () => {
    const html = [
      '<script crossorigin src="/legacy/app.js"></script>',
      '<link rel="stylesheet" crossorigin="anonymous" href="/legacy/app.css">',
      "<script crossorigin='use-credentials' src='/legacy/other.js'></script>",
    ].join("");

    const result = removeLegacyCrossOriginAttributes(html);

    expect(result).not.toMatch(/crossorigin/i);
    expect(result).toContain('src="/legacy/app.js"');
    expect(result).toContain('href="/legacy/app.css"');
    expect(result).toContain("src='/legacy/other.js'");
  });

  it("leaves unrelated markup unchanged", () => {
    const html = '<script id="app" src="/app.js"></script>';

    expect(removeLegacyCrossOriginAttributes(html)).toBe(html);
  });
});
