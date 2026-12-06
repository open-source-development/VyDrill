/**
 * The practice modes of the music engine.
 *
 * The planning document asks for three kinds of practice:
 *
 * * **ear training** — recognising the intervals, the chords and the keys
 *   by ear;
 * * **rhythm training** — keeping up with the pulse, with a metronome and
 *   with the music slowed down without changing its key; and
 * * **vocal practice** — singing along with the melody and being told when
 *   the voice is on the note.
 *
 * The exercises themselves are worked out here, away from the interface, so
 * that they can be tested and so that the screen only has to draw them.
 */

import { midiToFrequency, type DetectedPitch } from "./dsp/pitch";

/** The intervals the ear training asks for. */
export const INTERVALS = [
  { name: "Minor 2nd", semitones: 1 },
  { name: "Major 2nd", semitones: 2 },
  { name: "Minor 3rd", semitones: 3 },
  { name: "Major 3rd", semitones: 4 },
  { name: "Perfect 4th", semitones: 5 },
  { name: "Tritone", semitones: 6 },
  { name: "Perfect 5th", semitones: 7 },
  { name: "Minor 6th", semitones: 8 },
  { name: "Major 6th", semitones: 9 },
  { name: "Minor 7th", semitones: 10 },
  { name: "Major 7th", semitones: 11 },
  { name: "Octave", semitones: 12 },
] as const;

/** The chords the ear training asks for. */
export const CHORD_QUALITIES = [
  { name: "Major", intervals: [0, 4, 7] },
  { name: "Minor", intervals: [0, 3, 7] },
  { name: "Diminished", intervals: [0, 3, 6] },
  { name: "Augmented", intervals: [0, 4, 8] },
  { name: "Suspended 4th", intervals: [0, 5, 7] },
] as const;

/** One exercise of the ear training. */
export interface IntervalExercise {
  /** The number of semitones between the two notes. */
  semitones: number;
  /** The name of the interval. */
  name: string;
  /** The note the first sound is played at, as a MIDI number. */
  from: number;
  /** The note the second sound is played at, as a MIDI number. */
  to: number;
  /** The answers that are offered. */
  options: string[];
}

/** One exercise of the chord training. */
export interface ChordExercise {
  /** The root of the chord, as a MIDI number. */
  root: number;
  /** The name of the quality of the chord. */
  quality: string;
  /** The answers that are offered. */
  options: string[];
}

/** The notes the exercises are built around, from C3 to C5. */
const LOWEST_ROOT = 48;
const HIGHEST_ROOT = 72;

/** A source of randomness, so that the exercises can be tested. */
export type RandomSource = () => number;

/**
 * Build an exercise of the ear training.
 *
 * The two notes are played one after the other, and the listener is asked
 * which interval they heard.
 */
export function buildIntervalExercise(random: RandomSource = Math.random): IntervalExercise {
  const interval = INTERVALS[Math.floor(random() * INTERVALS.length)] ?? INTERVALS[0];
  const from = LOWEST_ROOT + Math.floor(random() * (HIGHEST_ROOT - LOWEST_ROOT));
  const options = INTERVALS.map((entry) => entry.name);
  return {
    semitones: interval.semitones,
    name: interval.name,
    from,
    to: from + interval.semitones,
    options,
  };
}

/**
 * Build an exercise of the chord training.
 *
 * A chord is played, and the listener is asked what kind of chord it was.
 */
export function buildChordExercise(random: RandomSource = Math.random): ChordExercise {
  const quality = CHORD_QUALITIES[Math.floor(random() * CHORD_QUALITIES.length)] ?? CHORD_QUALITIES[0];
  const root = LOWEST_ROOT + Math.floor(random() * (HIGHEST_ROOT - LOWEST_ROOT));
  const options = CHORD_QUALITIES.map((entry) => entry.name);
  return { root, quality: quality.name, options };
}

/** One step of a rhythm. */
export interface RhythmStep {
  /** How many steps into the bar the step falls. */
  beat: number;
  /** Whether the step is struck. */
  struck: boolean;
  /** Whether the step is accented. */
  accent: boolean;
}

/**
 * Build a rhythm to clap along with.
 *
 * The pattern is written in sixteenth notes, which is the grid the beat
 * grid of the music engine is drawn on.
 */
export function buildRhythmPattern(
  random: RandomSource = Math.random,
  bars = 1,
): RhythmStep[] {
  const steps: RhythmStep[] = [];
  const total = bars * 16;
  for (let step = 0; step < total; step += 1) {
    const onBeat = step % 4 === 0;
    const offBeat = step % 4 === 2;
    const struck = onBeat || (offBeat && random() > 0.45) || random() > 0.82;
    steps.push({ beat: step, struck, accent: onBeat });
  }
  return steps;
}

/** How the trainer is doing. */
export interface TrainerScore {
  /** How many questions were answered. */
  answered: number;
  /** How many of them were right. */
  correct: number;
}

/**
 * The ear trainer.
 *
 * It keeps the score and hands out the exercises.  The sounds themselves
 * are played by the interface, which owns the audio context.
 */
export class EarTrainer {
  private readonly random: RandomSource;
  private score: TrainerScore = { answered: 0, correct: 0 };
  private current: IntervalExercise | null = null;
  private currentChord: ChordExercise | null = null;

  constructor(random: RandomSource = Math.random) {
    this.random = random;
  }

  /** How the trainer is doing. */
  get result(): TrainerScore {
    return { ...this.score };
  }

  /** The interval exercise that is being asked. */
  get intervalExercise(): IntervalExercise {
    if (!this.current) this.current = buildIntervalExercise(this.random);
    return this.current;
  }

  /** The chord exercise that is being asked. */
  get chordExercise(): ChordExercise {
    if (!this.currentChord) this.currentChord = buildChordExercise(this.random);
    return this.currentChord;
  }

  /** Answer the interval exercise. */
  answerInterval(name: string): boolean {
    const exercise = this.intervalExercise;
    const right = name === exercise.name;
    this.score.answered += 1;
    if (right) this.score.correct += 1;
    this.current = null;
    return right;
  }

  /** Answer the chord exercise. */
  answerChord(name: string): boolean {
    const exercise = this.chordExercise;
    const right = name === exercise.quality;
    this.score.answered += 1;
    if (right) this.score.correct += 1;
    this.currentChord = null;
    return right;
  }
}

/**
 * How close a sung note is to the note that was wanted.
 *
 * The answer is in cents: a hundred cents is a semitone.  A singer within
 * twenty-five cents of the note is on it.
 */
export function comparePitch(sung: DetectedPitch, target: DetectedPitch): PitchComparison {
  const cents = (sung.midi - target.midi) * 100;
  if (Math.abs(cents) <= 25) return { cents, verdict: "in tune" };
  return { cents, verdict: cents < 0 ? "flat" : "sharp" };
}

/** How close a sung note is to the note that was wanted. */
export interface PitchComparison {
  /** The distance, in cents. A hundred cents is a semitone. */
  cents: number;
  /** Whether the note is flat, sharp, or on the note. */
  verdict: "flat" | "sharp" | "in tune";
}

/**
 * The frequency a note is played at, for the practice sounds.
 */
export function frequencyFor(midi: number): number {
  return midiToFrequency(midi);
}
