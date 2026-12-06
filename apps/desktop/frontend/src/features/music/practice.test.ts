import { describe, expect, it } from "vitest";

import {
  buildChordExercise,
  buildIntervalExercise,
  buildRhythmPattern,
  comparePitch,
  EarTrainer,
  frequencyFor,
  INTERVALS,
} from "./practice";

/** A source of randomness that always gives the same numbers. */
function seeded(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1103515245 + 12345) & 0x7fffffff;
    return state / 0x7fffffff;
  };
}

describe("the ear training", () => {
  it("builds an interval from the intervals it knows", () => {
    const exercise = buildIntervalExercise(seeded(7));
    expect(INTERVALS.some((interval) => interval.name === exercise.name)).toBe(true);
    expect(exercise.to - exercise.from).toBe(exercise.semitones);
    expect(exercise.options.length).toBe(INTERVALS.length);
  });

  it("builds the same exercise from the same numbers", () => {
    expect(buildIntervalExercise(seeded(3))).toEqual(buildIntervalExercise(seeded(3)));
  });

  it("builds a chord exercise", () => {
    const exercise = buildChordExercise(seeded(11));
    expect(exercise.root).toBeGreaterThanOrEqual(48);
    expect(exercise.root).toBeLessThanOrEqual(72);
    expect(exercise.options.length).toBeGreaterThan(3);
  });
});

describe("the rhythm", () => {
  it("builds a pattern of sixteenth notes", () => {
    const pattern = buildRhythmPattern(seeded(5), 1);
    expect(pattern.length).toBe(16);
    expect(pattern[0]?.accent).toBe(true);
  });

  it("builds two bars when it is asked for", () => {
    expect(buildRhythmPattern(seeded(5), 2).length).toBe(32);
  });
});

describe("the trainer", () => {
  it("keeps the score", () => {
    const trainer = new EarTrainer(seeded(9));
    const exercise = trainer.intervalExercise;
    expect(trainer.answerInterval(exercise.name)).toBe(true);
    expect(trainer.result.answered).toBe(1);
    expect(trainer.result.correct).toBe(1);
  });

  it("counts a wrong answer", () => {
    const trainer = new EarTrainer(seeded(9));
    const exercise = trainer.intervalExercise;
    const wrong = exercise.name === "Octave" ? "Major 3rd" : "Octave";
    expect(trainer.answerInterval(wrong)).toBe(false);
    expect(trainer.result.answered).toBe(1);
    expect(trainer.result.correct).toBe(0);
  });

  it("gives a new exercise after an answer", () => {
    const trainer = new EarTrainer(seeded(9));
    const first = trainer.intervalExercise;
    trainer.answerInterval(first.name);
    const second = trainer.intervalExercise;
    expect(second).not.toBe(first);
  });
});

describe("the voice", () => {
  const note = (midi: number) => ({
    frequency: frequencyFor(midi),
    midi,
    note: "A",
    cents: 0,
    clarity: 0.9,
  });

  it("says when the voice is on the note", () => {
    expect(comparePitch(note(69), note(69)).verdict).toBe("in tune");
  });

  it("says when the voice is flat", () => {
    expect(comparePitch(note(68), note(69)).verdict).toBe("flat");
  });

  it("says when the voice is sharp", () => {
    expect(comparePitch(note(70), note(69)).verdict).toBe("sharp");
  });

  it("counts the distance in cents", () => {
    expect(comparePitch(note(70), note(69)).cents).toBeCloseTo(100, 6);
  });
});
