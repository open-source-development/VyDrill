import { afterEach, describe, expect, it, vi } from "vitest";

describe("the application mode", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("builds the full application by default", async () => {
    vi.resetModules();
    const module = await import("@/config/app");

    expect(module.APP_MODE).toBe("full");
    expect(module.IS_YOUTUBE_APP).toBe(false);
    expect(module.APP_TITLE).toBe("VyDrill");
    expect(module.APP_TAGLINE).toBe("From Stream to Storage");
  });

  it("builds the YouTube player when the build asks for it", async () => {
    vi.stubEnv("VITE_APP_MODE", "youtube");
    vi.resetModules();
    const module = await import("@/config/app");

    expect(module.APP_MODE).toBe("youtube");
    expect(module.IS_YOUTUBE_APP).toBe(true);
    expect(module.APP_TITLE).toBe("VyDrill YouTube");
  });

  it("ignores an unknown mode and stays the full application", async () => {
    vi.stubEnv("VITE_APP_MODE", "something-else");
    vi.resetModules();
    const module = await import("@/config/app");

    expect(module.IS_YOUTUBE_APP).toBe(false);
  });
});
