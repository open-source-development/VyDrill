/**
 * Tests for the harness that mounts the desktop bridge in front of the engine.
 *
 * The interface tests reach the real engine through this harness, so the
 * harness's own behaviour matters: above all the recording of the
 * machine-readable error code, which is what lets a test tell a bot
 * challenge on the runner apart from a genuine fault in the product.
 */

import { describe, expect, it } from "vitest";

import { isEnvironmentFailure, mountBridge, type EngineClient } from "@/test/engine";

/** An engine that answers every command with the given error. */
function refusingEngine(code: string, message: string): EngineClient {
  return {
    request: async () => ({
      ok: false,
      error: { code, message, retryable: true },
    }),
    onEvent: () => () => {},
  } as unknown as EngineClient;
}

describe("the bridge harness", () => {
  it("records the machine-readable code of a refused command", async () => {
    const bridge = mountBridge(
      refusingEngine(
        "SOURCE_CHALLENGE_FAILED",
        "YouTube presented a bot-confirmation challenge that could not be completed.",
      ),
    );

    try {
      const response = await fetch("/api/v1/source.discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: "https://www.youtube.com/watch?v=jNQXAC9IVRw" }),
      });
      const body = await response.json();

      // The bridge answers HTTP 200 with an error envelope, exactly as the
      // real bridge does.
      expect(response.status).toBe(200);
      expect(body.ok).toBe(false);
      expect(body.error.code).toBe("SOURCE_CHALLENGE_FAILED");

      // The code is recorded so the test can act on it.
      expect(bridge.errors).toHaveLength(1);
      expect(bridge.errors[0].code).toBe("SOURCE_CHALLENGE_FAILED");
      expect(bridge.errors[0].message).toContain("bot-confirmation challenge");
    } finally {
      bridge.restore();
    }
  });

  it("keeps the refusals in the order they arrived", async () => {
    const bridge = mountBridge(refusingEngine("NETWORK_TIMEOUT", "the source timed out"));

    try {
      await fetch("/api/v1/source.discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: "https://example.invalid/watch" }),
      });
      await fetch("/api/v1/source.discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: "https://example.invalid/watch?v=2" }),
      });

      expect(bridge.errors).toHaveLength(2);
      expect(bridge.errors[0].code).toBe("NETWORK_TIMEOUT");
      expect(bridge.errors[1].code).toBe("NETWORK_TIMEOUT");
    } finally {
      bridge.restore();
    }
  });

  it("tells a machine's refusal apart from a product's fault", () => {
    // The machine could not reach the source.
    expect(isEnvironmentFailure("SOURCE_CHALLENGE_FAILED")).toBe(true);
    expect(isEnvironmentFailure("SOURCE_ACCESS_RESTRICTED")).toBe(true);
    expect(isEnvironmentFailure("SOURCE_RATE_LIMITED")).toBe(true);
    expect(isEnvironmentFailure("SOURCE_UNAVAILABLE")).toBe(true);
    expect(isEnvironmentFailure("NETWORK_ERROR")).toBe(true);
    expect(isEnvironmentFailure("NETWORK_TIMEOUT")).toBe(true);
    expect(isEnvironmentFailure("NETWORK_CONNECTION_FAILED")).toBe(true);

    // The product is at fault.
    expect(isEnvironmentFailure("SOURCE_NOT_SUPPORTED")).toBe(false);
    expect(isEnvironmentFailure("SOURCE_PERMISSION_DENIED")).toBe(false);
    expect(isEnvironmentFailure("INPUT_INVALID_URL")).toBe(false);
    expect(isEnvironmentFailure("INTERNAL_ERROR")).toBe(false);

    // No code at all.
    expect(isEnvironmentFailure(null)).toBe(false);
    expect(isEnvironmentFailure(undefined)).toBe(false);
    expect(isEnvironmentFailure("")).toBe(false);
  });
});
