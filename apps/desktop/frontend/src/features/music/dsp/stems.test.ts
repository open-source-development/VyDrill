import { describe, expect, it } from "vitest";

import { add, peakOf, sine } from "../testing/signals";
import {
  mixStems,
  NEUTRAL_STEMS,
  NO_STEM_MUTES,
  NO_STEM_SOLOS,
  separateStems,
  STEM_NAMES,
} from "./stems";

describe("separating a recording", () => {
  it("keeps the low sound in the bass", () => {
    const low = sine(80, 1, 44100, 0.5);
    const stems = separateStems([low], 44100);
    expect(peakOf(stems.bass)).toBeGreaterThan(peakOf(stems.vocals) * 5);
  });

  it("keeps the high sound in the drums", () => {
    const high = sine(9000, 1, 44100, 0.5);
    const stems = separateStems([high], 44100);
    expect(peakOf(stems.drums)).toBeGreaterThan(peakOf(stems.bass) * 5);
  });

  it("gives back what was put in when everything is played", () => {
    const music = add(sine(120, 1, 44100, 0.4), sine(1200, 1, 44100, 0.3));
    const stems = separateStems([music], 44100);
    const mixed = mixStems(stems, NEUTRAL_STEMS, NO_STEM_MUTES, NO_STEM_SOLOS);
    expect(peakOf(mixed)).toBeCloseTo(peakOf(music), 1);
  });

  it("plays one family on its own when it is soloed", () => {
    const music = add(sine(120, 1, 44100, 0.4), sine(1200, 1, 44100, 0.3));
    const stems = separateStems([music], 44100);
    const solos = { vocals: false, drums: false, bass: true, other: false };
    const mixed = mixStems(stems, NEUTRAL_STEMS, NO_STEM_MUTES, solos);
    expect(peakOf(mixed)).toBeLessThan(peakOf(music) * 0.9);
  });

  it("plays nothing when every family is muted", () => {
    const music = sine(120, 1, 44100, 0.4);
    const stems = separateStems([music], 44100);
    const mutes = { vocals: true, drums: true, bass: true, other: true };
    const mixed = mixStems(stems, NEUTRAL_STEMS, mutes, NO_STEM_SOLOS);
    expect(peakOf(mixed)).toBe(0);
  });

  it("has four families", () => {
    expect(STEM_NAMES).toEqual(["vocals", "drums", "bass", "other"]);
  });
});
