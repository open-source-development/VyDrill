/**
 * What the engine makes of a recording.
 *
 * Everything the music engine shows about a track — its tempo, its key, the
 * chords it plays and the melody it sings — is worked out here, from the
 * sound alone.  The planning document lists the steps: the energy of the
 * sound is measured, the moments that stand out are picked out as onsets,
 * the pulse is read from them, the pitches are collected into a chroma, and
 * the chroma is matched against the scales and the chords.
 */

import { chordAt, computeChroma, estimateChords, estimateKey, type ChordEvent, type KeyEstimate } from "./dsp/chroma";
import { detectPitchTrackSpectral, type DetectedPitch } from "./dsp/pitch";
import { analyseTempo } from "./dsp/tempo";
import { toMono } from "./dsp/timeStretch";

/** The shape of the audio the analysis works on. */
export interface AudioData {
  /** How many samples are taken in a second. */
  sampleRate: number;
  /** How many channels the recording has. */
  numberOfChannels: number;
  /** How many samples there are in one channel. */
  length: number;
  /** The samples of one channel. */
  getChannelData(channel: number): Float32Array<ArrayBufferLike>;
}

/** One note of the melody, and when it was sung. */
export interface NotePoint {
  /** When the note was sung, in seconds. */
  time: number;
  /** The note itself. */
  pitch: DetectedPitch;
}

/** Everything the engine knows about a recording. */
export interface TrackAnalysis {
  /** The length of the recording, in seconds. */
  duration: number;
  /** The tempo, in beats a minute. */
  bpm: number;
  /** The times of the beats, in seconds. */
  beats: number[];
  /** The times of the moments that stand out, in seconds. */
  onsets: number[];
  /** The key the recording is in. */
  key: KeyEstimate | null;
  /** The chords, in the order they are played. */
  chords: ChordEvent[];
  /** The melody. */
  notes: NotePoint[];
  /** The shape of the recording, as the peaks of its loudness. */
  peaks: number[];
}

/** How the analysis may be steered. */
export interface AnalysisOptions {
  /**
   * How far apart two notes are measured, in samples.
   *
   * A larger step means a shorter analysis and a coarser melody.
   */
  noteHop?: number;
  /** How many notes are kept at most. */
  maximumNotes?: number;
  /** How many peaks the shape of the recording is drawn with. */
  peakCount?: number;
}

/**
 * The shape of a recording, as the peaks of its loudness.
 *
 * The interface draws the recording from these, so it needs one number for
 * every pixel of the display rather than one for every sample.
 */
export function buildPeaks(channels: Float32Array<ArrayBufferLike>[], buckets: number): number[] {
  const peaks: number[] = new Array(Math.max(1, buckets)).fill(0);
  const length = channels[0]?.length ?? 0;
  if (length === 0) return peaks;
  const size = peaks.length;
  for (let index = 0; index < length; index += 1) {
    const bucket = Math.min(size - 1, Math.floor((index / length) * size));
    let value = 0;
    for (const channel of channels) {
      const sample = Math.abs(channel[index] ?? 0);
      if (sample > value) value = sample;
    }
    if (value > peaks[bucket]) peaks[bucket] = value;
  }
  // The peaks are scaled so that the loudest one is one.
  let loudest = 0;
  for (const peak of peaks) if (peak > loudest) loudest = peak;
  if (loudest > 0) {
    for (let index = 0; index < peaks.length; index += 1) {
      peaks[index] = (peaks[index] ?? 0) / loudest;
    }
  }
  return peaks;
}

/**
 * Work out everything the engine knows about a recording.
 *
 * The work is spread over the whole recording, so a long track takes a
 * moment to be read — the interface says so while it happens.
 */
export function analyseTrack(audio: AudioData, options: AnalysisOptions = {}): TrackAnalysis {
  const noteHop = options.noteHop ?? 2048;
  const maximumNotes = options.maximumNotes ?? 3000;
  const peakCount = options.peakCount ?? 600;

  const channels: Float32Array<ArrayBufferLike>[] = [];
  for (let channel = 0; channel < Math.max(1, audio.numberOfChannels); channel += 1) {
    channels.push(audio.getChannelData(channel));
  }
  const mono = toMono(channels);
  const duration = audio.length / Math.max(1, audio.sampleRate);

  const tempo = analyseTempo(mono, audio.sampleRate, duration);
  const chroma = computeChroma(mono, audio.sampleRate);
  const key = estimateKey(chroma);
  const chords = estimateChords(chroma);

  const notes: NotePoint[] = [];
  const detected = detectPitchTrackSpectral(
    mono,
    audio.sampleRate,
    2048,
    noteHop,
    0.35,
  );
  for (const point of detected) {
    if (notes.length >= maximumNotes) break;
    notes.push({ time: point.time, pitch: point.pitch });
  }

  return {
    duration,
    bpm: tempo.bpm,
    beats: tempo.beats,
    onsets: tempo.onsets,
    key,
    chords,
    notes,
    peaks: buildPeaks(channels, peakCount),
  };
}

/**
 * The note that is being sung at a given moment.
 *
 * The nearest note before the moment is the one that is heard, because a
 * singer holds a note for a while.
 */
export function noteAt(notes: NotePoint[], time: number): NotePoint | null {
  let found: NotePoint | null = null;
  for (const note of notes) {
    if (note.time > time + 0.5) break;
    found = note;
  }
  return found;
}

/**
 * The chord that is being played at a given moment.
 */
export function chordPlayingAt(chords: ChordEvent[], time: number): ChordEvent | null {
  return chordAt(chords, time);
}

/**
 * How well two notes agree.
 *
 * The distance is counted in cents, so a hundred means a semitone.  It is
 * used by the practice modes, which compare the note the learner plays
 * with the note of the melody.
 */
export function centsBetween(first: DetectedPitch, second: DetectedPitch): number {
  return (first.midi - second.midi) * 100;
}
