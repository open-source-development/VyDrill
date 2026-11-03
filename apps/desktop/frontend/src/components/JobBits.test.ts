import { describe, expect, it } from "vitest";

import { JOB_STATE_META } from "@/components/JobBits";
import { JobState } from "@/types";

describe("job state metadata", () => {
  const states: JobState[] = [
    "DISCOVERING",
    "READY",
    "QUEUED",
    "DOWNLOADING",
    "PAUSED",
    "PROCESSING",
    "VERIFYING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
  ];

  it("has an entry for every state", () => {
    for (const state of states) {
      expect(JOB_STATE_META[state]).toBeDefined();
      expect(JOB_STATE_META[state].label.length).toBeGreaterThan(0);
    }
  });

  it("never uses colour as the only signal", () => {
    // Every state carries both a text label and an icon.
    for (const state of states) {
      expect(typeof JOB_STATE_META[state].label).toBe("string");
      expect(JOB_STATE_META[state].icon).toBeDefined();
    }
  });

  it("distinguishes terminal states", () => {
    expect(JOB_STATE_META.COMPLETED.tone).toBe("success");
    expect(JOB_STATE_META.FAILED.tone).toBe("error");
    expect(JOB_STATE_META.CANCELLED.tone).toBe("neutral");
  });

  it("distinguishes active states", () => {
    expect(JOB_STATE_META.DOWNLOADING.tone).toBe("primary");
    expect(JOB_STATE_META.PROCESSING.tone).toBe("secondary");
    expect(JOB_STATE_META.VERIFYING.tone).toBe("secondary");
  });
});
