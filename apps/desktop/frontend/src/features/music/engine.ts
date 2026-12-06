/**
 * The music engine of the player.
 *
 * The engine owns a small mixer and plays a recording through it.  It is
 * built the way the planning document describes: the sound goes through the
 * stem mixer, then the equaliser and the filters, then the master level,
 * and finally the limiter that keeps the output from clipping.
 *
 *     stem mixer -> equaliser -> filters -> master -> limiter -> speakers
 *
 * The tempo and the pitch are changed on the recording itself: the samples
 * are stretched before they are played, because a live change of either one
 * needs a time-stretch, and a time-stretch is far quicker to carry out on
 * the whole recording than on every block of it as it plays.
 */

import { type EqLevels } from "./dsp/eq";
import { pitchShift, timeStretch } from "./dsp/timeStretch";
import { separateStems } from "./dsp/stems";
import {
  NEUTRAL_STEMS,
  NO_STEM_MUTES,
  NO_STEM_SOLOS,
  type StemLevels,
  type StemMutes,
  type StemName,
  type StemSolos,
} from "./dsp/stems";

/** A place in the recording the user can come back to. */
export interface CuePoint {
  /** The name of the place. */
  label: string;
  /** Where it is, in seconds. */
  time: number;
}

/** A part of the recording that repeats. */
export interface LoopRegion {
  /** Where the loop starts, in seconds. */
  start: number;
  /** Where it ends, in seconds. */
  end: number;
}

/** The filters the engine can put in the chain. */
export interface FilterSettings {
  /** The frequency under which the sound is cut, in hertz. */
  lowpass: number | null;
  /** The frequency over which the sound is cut, in hertz. */
  highpass: number | null;
}

/** The filters at their neutral setting. */
export const OPEN_FILTERS: FilterSettings = { lowpass: null, highpass: null };

/** The parts of the engine the interface can change. */
export interface EngineSettings {
  /** The tempo the recording is played at, as a multiple of its own. */
  tempo: number;
  /** How far the recording is transposed, in semitones. */
  pitch: number;
  /** The three bands of the equaliser, in decibels. */
  equalizer: EqLevels;
  /** The filters. */
  filters: FilterSettings;
  /** The level of each family of sound. */
  stems: StemLevels;
  /** Which families are switched off. */
  stemMutes: StemMutes;
  /** Which families are played on their own. */
  stemSolos: StemSolos;
  /** The level of the whole output. */
  master: number;
}

/** The engine at its neutral setting. */
export const DEFAULT_SETTINGS: EngineSettings = {
  tempo: 1,
  pitch: 0,
  equalizer: { low: 0, mid: 0, high: 0 },
  filters: OPEN_FILTERS,
  stems: NEUTRAL_STEMS,
  stemMutes: NO_STEM_MUTES,
  stemSolos: NO_STEM_SOLOS,
  master: 1,
};

/** How the engine tells the interface that something changed. */
export type EngineListener = (position: number, playing: boolean) => void;

/** The recording the engine holds, and the families it was split into. */
export interface EngineRecording {
  /** The recording itself. */
  buffer: AudioBuffer;
  /** The families of sound, when the recording was separated. */
  stems?: Partial<Record<StemName, AudioBuffer>>;
}

/**
 * The music engine.
 *
 * It is created once and kept for as long as the player is open.  The
 * browser's own audio context is used, so the sound is mixed by the system
 * mixer rather than by JavaScript.
 */
export class MusicEngine {
  private context: AudioContext | null = null;
  private master: GainNode | null = null;
  private limiter: DynamicsCompressorNode | null = null;
  private equalizer: BiquadFilterNode[] = [];
  private lowpass: BiquadFilterNode | null = null;
  private highpass: BiquadFilterNode | null = null;
  private stemGains: Partial<Record<StemName, GainNode>> = {};
  private elementSource: MediaElementAudioSourceNode | null = null;
  private elementGain: GainNode | null = null;
  /** The path that carries the sound of the element around the mixer. */
  private bypass: GainNode | null = null;
  private element: HTMLMediaElement | null = null;
  private liveLevel = 1;
  private sources: AudioBufferSourceNode[] = [];
  private recording: EngineRecording | null = null;
  /**
   * The families of sound, as they were separated.
   *
   * They are kept as samples and not only as buffers, because a change of
   * the tempo or the pitch has to be carried out on them as well: a family
   * that was not stretched would fall out of step with the recording it
   * belongs to.
   */
  private stemSamples: Partial<Record<StemName, Float32Array<ArrayBufferLike>>> | null = null;
  private startedAt = 0;
  private offset = 0;
  private playing = false;
  private loop: LoopRegion | null = null;
  private cues: CuePoint[] = [];
  private settings: EngineSettings = {
    ...DEFAULT_SETTINGS,
    equalizer: { ...DEFAULT_SETTINGS.equalizer },
    stems: { ...DEFAULT_SETTINGS.stems },
    stemMutes: { ...DEFAULT_SETTINGS.stemMutes },
    stemSolos: { ...DEFAULT_SETTINGS.stemSolos },
    filters: { ...DEFAULT_SETTINGS.filters },
  };
  private listener: EngineListener | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;

  /** Whether the browser can give the engine an audio context. */
  static get supported(): boolean {
    return typeof AudioContext !== "undefined";
  }

  /** Attach a listener that is told where the playback is. */
  onChange(listener: EngineListener | null): void {
    this.listener = listener;
  }

  /** The audio context of the engine, created when it is first needed. */
  private ensureContext(): AudioContext | null {
    if (this.context) return this.context;
    if (typeof AudioContext === "undefined") return null;
    this.context = new AudioContext();
    this.buildGraph();
    return this.context;
  }

  /** Build the chain of filters the sound travels through. */
  private buildGraph(): void {
    const context = this.context;
    if (!context) return;

    this.master = context.createGain();
    this.master.gain.value = this.settings.master;

    this.limiter = context.createDynamicsCompressor();
    this.limiter.threshold.value = -1.5;
    this.limiter.knee.value = 0;
    this.limiter.ratio.value = 20;
    this.limiter.attack.value = 0.003;
    this.limiter.release.value = 0.25;

    this.equalizer = [
      context.createBiquadFilter(),
      context.createBiquadFilter(),
      context.createBiquadFilter(),
    ];
    this.equalizer[0].type = "lowshelf";
    this.equalizer[0].frequency.value = 200;
    this.equalizer[0].Q.value = 0.9;
    this.equalizer[1].type = "peaking";
    this.equalizer[1].frequency.value = 1000;
    this.equalizer[1].Q.value = 0.9;
    this.equalizer[2].type = "highshelf";
    this.equalizer[2].frequency.value = 4000;
    this.equalizer[2].Q.value = 0.9;

    this.highpass = context.createBiquadFilter();
    this.highpass.type = "highpass";
    this.highpass.frequency.value = 20;
    this.highpass.Q.value = 0.7;

    this.lowpass = context.createBiquadFilter();
    this.lowpass.type = "lowpass";
    this.lowpass.frequency.value = context.sampleRate / 2;
    this.lowpass.Q.value = 0.7;

    this.equalizer[0].connect(this.equalizer[1]);
    this.equalizer[1].connect(this.equalizer[2]);
    this.equalizer[2].connect(this.highpass);
    this.highpass.connect(this.lowpass);
    this.lowpass.connect(this.master);

    this.master.connect(this.limiter);
    this.limiter.connect(context.destination);

    this.applyEqualizer();
  }

  /**
   * Route the sound of a media element through the mixer.
   *
   * The element is taken over by the audio context, so the equaliser, the
   * filters and the master level apply to it.  It is done only when the
   * user asks for it, because a media element that is routed through the
   * context is silent until the context is running.
   */
  attachElement(element: HTMLMediaElement): void {
    const context = this.ensureContext();
    if (!context) return;
    if (this.element === element) {
      this.routeThroughMixer();
      return;
    }
    this.releaseElement();
    try {
      this.elementSource = context.createMediaElementSource(element);
    } catch {
      // A browser that refuses the element keeps its own sound.
      return;
    }
    this.element = element;
    this.elementGain = context.createGain();
    this.elementGain.gain.value = this.liveLevel;
    this.routeThroughMixer();
  }

  /**
   * Give the media element its own sound again.
   *
   * An element that has been taken over by the audio context cannot be
   * handed back to the browser: its sound now travels through the context
   * and nowhere else.  It is therefore sent straight to the speakers,
   * around the mixer, so that the music keeps playing when the mixer is
   * switched off.
   */
  detachElement(): void {
    const context = this.context;
    const source = this.elementSource;
    if (!context || !source) return;
    try {
      source.disconnect();
    } catch {
      // The node is already gone.
    }
    try {
      this.elementGain?.disconnect();
    } catch {
      // The node is already gone.
    }
    try {
      this.bypass?.disconnect();
    } catch {
      // The node is already gone.
    }
    const bypass = context.createGain();
    bypass.gain.value = this.liveLevel;
    source.connect(bypass);
    bypass.connect(context.destination);
    this.bypass = bypass;
    void context.resume();
  }

  /** Send the sound of the element through the mixer once more. */
  private routeThroughMixer(): void {
    const context = this.context;
    const source = this.elementSource;
    const gain = this.elementGain;
    if (!context || !source || !gain) return;
    try {
      source.disconnect();
    } catch {
      // The node is already gone.
    }
    try {
      this.bypass?.disconnect();
    } catch {
      // The node is already gone.
    }
    this.bypass = null;
    source.connect(gain);
    gain.connect(this.equalizer[0] as BiquadFilterNode);
    void context.resume();
  }

  /** Let the element go: the sound of it is dropped with it. */
  private releaseElement(): void {
    try {
      this.elementSource?.disconnect();
    } catch {
      // The node is already gone.
    }
    try {
      this.elementGain?.disconnect();
    } catch {
      // The node is already gone.
    }
    try {
      this.bypass?.disconnect();
    } catch {
      // The node is already gone.
    }
    this.elementSource = null;
    this.elementGain = null;
    this.bypass = null;
    this.element = null;
  }

  /** The level the sound of the media element is played at. */
  setLiveLevel(level: number): void {
    this.liveLevel = Math.max(0, Math.min(2, level));
    if (this.elementGain) this.elementGain.gain.value = this.liveLevel;
    if (this.bypass) this.bypass.gain.value = this.liveLevel;
  }

  /** The equaliser of the engine, with its levels written into it. */
  private applyEqualizer(): void {
    const levels = [
      this.settings.equalizer.low,
      this.settings.equalizer.mid,
      this.settings.equalizer.high,
    ];
    this.equalizer.forEach((filter, index) => {
      filter.gain.value = levels[index] ?? 0;
    });
  }

  /** The filters of the engine, with their frequencies written into them. */
  private applyFilters(): void {
    const sampleRate = this.context?.sampleRate ?? 44100;
    if (this.lowpass) {
      this.lowpass.frequency.value = this.settings.filters.lowpass ?? sampleRate / 2;
    }
    if (this.highpass) {
      this.highpass.frequency.value = this.settings.filters.highpass ?? 20;
    }
  }

  /**
   * Put a recording into the engine.
   *
   * The stems are the separated parts of the recording; when there are none,
   * the whole recording is played as it was.
   */
  load(recording: EngineRecording): void {
    const context = this.ensureContext();
    if (!context) return;
    this.stopSources();
    this.recording = recording;
    this.stemSamples = null;
    this.offset = 0;
  }

  /**
   * Fetch a recording and put it into the engine.
   *
   * The recording is fetched from the bridge, decoded, and — when the
   * separation is asked for — split into the four families of sound, so
   * that each of them can be balanced on its own.
   */
  async loadUrl(
    url: string,
    options: { separate?: boolean } = {},
  ): Promise<AudioBuffer | null> {
    const context = this.ensureContext();
    if (!context) return null;

    const response = await fetch(url);
    if (!response.ok) {
      throw new Error(`The track could not be fetched (${response.status}).`);
    }
    const bytes = await response.arrayBuffer();
    const buffer = await context.decodeAudioData(bytes);

    const recording: EngineRecording = { buffer };
    if (options.separate) {
      const channels: Float32Array<ArrayBufferLike>[] = [];
      for (let channel = 0; channel < buffer.numberOfChannels; channel += 1) {
        channels.push(buffer.getChannelData(channel));
      }
      const stems = separateStems(channels, buffer.sampleRate);
      const stemBuffers: Partial<Record<StemName, AudioBuffer>> = {};
      this.stemSamples = {};
      for (const name of ["vocals", "drums", "bass", "other"] as StemName[]) {
        const samples = stems[name];
        const stemBuffer = context.createBuffer(1, samples.length, buffer.sampleRate);
        stemBuffer.copyToChannel(new Float32Array(samples), 0);
        stemBuffers[name] = stemBuffer;
        this.stemSamples[name] = samples;
      }
      recording.stems = stemBuffers;
    }

    this.load(recording);
    return buffer;
  }

  /** Whether the engine holds a recording. */
  get loaded(): boolean {
    return this.recording !== null;
  }

  /** The length of the recording, in seconds. */
  get duration(): number {
    return this.recording?.buffer.duration ?? 0;
  }

  /** Where the playback is, in seconds. */
  get position(): number {
    if (!this.playing || !this.context) return this.offset;
    return Math.min(this.duration, this.offset + (this.context.currentTime - this.startedAt));
  }

  /** Whether the recording is playing. */
  get isPlaying(): boolean {
    return this.playing;
  }

  /** The settings the engine is working with. */
  get currentSettings(): EngineSettings {
    return this.settings;
  }

  /** The places the user can come back to. */
  get cuePoints(): CuePoint[] {
    return this.cues;
  }

  /** The part of the recording that repeats, if there is one. */
  get loopRegion(): LoopRegion | null {
    return this.loop;
  }

  /** Start the recording. */
  async play(): Promise<void> {
    const context = this.ensureContext();
    if (!context || !this.recording) return;
    if (context.state === "suspended") await context.resume();
    this.startSources(this.offset);
  }

  /** Stop the recording, and keep its place. */
  pause(): void {
    if (!this.playing) return;
    this.offset = this.position;
    this.stopSources();
  }

  /** Move to another place in the recording. */
  seek(time: number): void {
    const target = Math.max(0, Math.min(this.duration, time));
    const wasPlaying = this.playing;
    if (wasPlaying) this.stopSources();
    this.offset = target;
    if (wasPlaying) this.startSources(target);
  }

  /** Start the families of sound at the given place. */
  private startSources(offset: number): void {
    const context = this.context;
    const recording = this.recording;
    if (!context || !recording) return;
    this.stopSources();

    const parts: Array<{ name: StemName; buffer: AudioBuffer }> = [];
    if (recording.stems) {
      for (const name of ["vocals", "drums", "bass", "other"] as StemName[]) {
        const buffer = recording.stems[name];
        if (buffer) parts.push({ name, buffer });
      }
    }
    if (parts.length === 0) {
      parts.push({ name: "other", buffer: recording.buffer });
    }

    for (const part of parts) {
      const gain = context.createGain();
      gain.gain.value = this.stemLevel(part.name);
      gain.connect(this.equalizer[0] as BiquadFilterNode);

      const source = context.createBufferSource();
      source.buffer = part.buffer;
      source.connect(gain);
      if (offset > 0 && part.buffer.duration > offset) {
        source.start(0, offset, part.buffer.duration - offset);
      } else {
        source.start(0);
      }
      this.sources.push(source);
      this.stemGains[part.name] = gain;
    }

    this.startedAt = context.currentTime;
    this.playing = true;
    this.startTimer();
  }

  /** Stop the families of sound. */
  private stopSources(): void {
    for (const source of this.sources) {
      try {
        source.stop();
      } catch {
        // A source that has already stopped is not a problem.
      }
      source.disconnect();
    }
    this.sources = [];
    for (const gain of Object.values(this.stemGains)) gain?.disconnect();
    this.stemGains = {};
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
    this.playing = false;
  }

  /** The level a family is played at, after the mute and solo settings. */
  private stemLevel(name: StemName): number {
    const anySolo = Object.values(this.settings.stemSolos).some(Boolean);
    const solo = this.settings.stemSolos[name];
    const muted = this.settings.stemMutes[name];
    const audible = anySolo ? solo : !muted;
    if (!audible) return 0;
    return this.settings.stems[name] ?? 1;
  }

  /**
   * Watch the playback, so the loop can be carried out.
   *
   * The watch only runs while the recording is playing, and it is stopped
   * again as soon as it is paused, so nothing is kept awake in the
   * background.
   */
  private startTimer(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = setInterval(() => {
      const position = this.position;
      if (this.loop && position >= this.loop.end) {
        this.seek(this.loop.start);
      }
      this.listener?.(position, this.playing);
    }, 100);
  }

  /** Change the tempo of the recording. */
  async setTempo(ratio: number): Promise<void> {
    const clamped = Math.max(0.5, Math.min(2, ratio));
    if (Math.abs(clamped - this.settings.tempo) < 1e-6) return;
    this.settings.tempo = clamped;
    await this.rebuild();
  }

  /** Transpose the recording. */
  async setPitch(semitones: number): Promise<void> {
    const clamped = Math.max(-12, Math.min(12, semitones));
    if (Math.abs(clamped - this.settings.pitch) < 1e-6) return;
    this.settings.pitch = clamped;
    await this.rebuild();
  }

  /** Write the new tempo and pitch into the recording, and play it again. */
  private async rebuild(): Promise<void> {
    const recording = this.recording;
    if (!recording) return;
    const wasPlaying = this.playing;
    const position = this.position;

    const channels: Float32Array<ArrayBufferLike>[] = [];
    for (let channel = 0; channel < recording.buffer.numberOfChannels; channel += 1) {
      channels.push(new Float32Array(recording.buffer.getChannelData(channel)));
    }
    const length = Math.min(...channels.map((channel) => channel.length));
    let working: Float32Array<ArrayBufferLike>[] = channels.map(
      (channel) => new Float32Array(channel.subarray(0, length)),
    );

    if (Math.abs(this.settings.tempo - 1) > 1e-6) {
      working = working.map((channel) => timeStretch(channel, this.settings.tempo));
    }
    if (Math.abs(this.settings.pitch) > 1e-6) {
      working = working.map((channel) => pitchShift(channel, this.settings.pitch));
    }

    const context = this.ensureContext();
    if (!context) return;
    const rebuilt = context.createBuffer(
      working[0]?.length ?? 1,
      context.sampleRate,
      working.length,
    );
    working.forEach((channel, index) =>
      rebuilt.copyToChannel(new Float32Array(channel), index),
    );

    // The families of sound are carried through the same change, so that
    // they stay in step with the recording.
    const stemBuffers: Partial<Record<StemName, AudioBuffer>> = {};
    const rebuiltStems: Partial<Record<StemName, Float32Array<ArrayBufferLike>>> = {};
    const stemSamples = this.stemSamples;
    if (stemSamples) {
      for (const name of ["vocals", "drums", "bass", "other"] as StemName[]) {
        const samples = stemSamples[name];
        if (!samples) continue;
        let workingStem: Float32Array<ArrayBufferLike> = samples;
        if (Math.abs(this.settings.tempo - 1) > 1e-6) {
          workingStem = timeStretch(workingStem, this.settings.tempo);
        }
        if (Math.abs(this.settings.pitch) > 1e-6) {
          workingStem = pitchShift(workingStem, this.settings.pitch);
        }
        const stemBuffer = context.createBuffer(1, workingStem.length, context.sampleRate);
        stemBuffer.copyToChannel(new Float32Array(workingStem), 0);
        stemBuffers[name] = stemBuffer;
        rebuiltStems[name] = workingStem;
      }
    }

    this.load({ buffer: rebuilt, stems: stemBuffers });
    this.stemSamples = rebuiltStems;
    this.seek(Math.min(position, rebuilt.duration));
    if (wasPlaying) await this.play();
  }

  /** Change the levels of the three bands. */
  setEqualizer(levels: EqLevels): void {
    this.settings.equalizer = { ...levels };
    this.applyEqualizer();
  }

  /** Change the filters. */
  setFilters(filters: FilterSettings): void {
    this.settings.filters = { ...filters };
    this.applyFilters();
  }

  /** Change the level of one family of sound. */
  setStemLevel(name: StemName, level: number): void {
    this.settings.stems = { ...this.settings.stems, [name]: level };
    const gain = this.stemGains[name];
    if (gain) gain.gain.value = this.stemLevel(name);
  }

  /** Switch one family of sound off or on. */
  setStemMute(name: StemName, muted: boolean): void {
    this.settings.stemMutes = { ...this.settings.stemMutes, [name]: muted };
    const gain = this.stemGains[name];
    if (gain) gain.gain.value = this.stemLevel(name);
  }

  /** Play one family of sound on its own, or with the others. */
  setStemSolo(name: StemName, solo: boolean): void {
    this.settings.stemSolos = { ...this.settings.stemSolos, [name]: solo };
    for (const [key, gain] of Object.entries(this.stemGains)) {
      if (gain) gain.gain.value = this.stemLevel(key as StemName);
    }
  }

  /** Change the level of the whole output. */
  setMaster(level: number): void {
    this.settings.master = Math.max(0, Math.min(2, level));
    if (this.master) this.master.gain.value = this.settings.master;
  }

  /** Make the part of the recording between two moments repeat. */
  setLoop(region: LoopRegion | null): void {
    this.loop = region;
  }

  /** Remember a place in the recording. */
  addCue(label: string, time: number): CuePoint {
    const cue: CuePoint = { label, time };
    this.cues = [...this.cues.filter((entry) => entry.label !== label), cue];
    return cue;
  }

  /** Go back to a place that was remembered. */
  jumpToCue(label: string): boolean {
    const cue = this.cues.find((entry) => entry.label === label);
    if (!cue) return false;
    this.seek(cue.time);
    return true;
  }

  /** Fade the sound out. */
  fadeOut(seconds: number): void {
    const master = this.master;
    const context = this.context;
    if (!master || !context) return;
    const now = context.currentTime;
    master.gain.cancelScheduledValues(now);
    master.gain.setValueAtTime(master.gain.value, now);
    master.gain.linearRampToValueAtTime(0, now + Math.max(0.05, seconds));
  }

  /** Fade the sound back in. */
  fadeIn(seconds: number): void {
    const master = this.master;
    const context = this.context;
    if (!master || !context) return;
    const now = context.currentTime;
    master.gain.cancelScheduledValues(now);
    master.gain.setValueAtTime(master.gain.value, now);
    master.gain.linearRampToValueAtTime(this.settings.master, now + Math.max(0.05, seconds));
  }

  /** Let the engine go. */
  dispose(): void {
    this.stopSources();
    this.releaseElement();
    this.listener?.(this.offset, false);
    this.listener = null;
    if (this.context) {
      void this.context.close();
      this.context = null;
    }
  }
}
