/**
 * The metronome of the rhythm training.
 *
 * The click is scheduled a little ahead of the time it is heard, because a
 * timer that fires exactly when the beat is due is never late enough: the
 * sound itself takes a moment to reach the speakers.  A quarter of a second
 * of lead time is enough to keep the clicks exact.
 */

/** How far ahead the clicks are scheduled, in seconds. */
const LOOK_AHEAD_SECONDS = 0.25;

/** How often the scheduler wakes up, in milliseconds. */
const TICK_INTERVAL_MS = 25;

/** The metronome. */
export class Metronome {
  private context: AudioContext | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private nextBeat = 0;
  private beat = 0;
  private beatsPerMinute = 120;
  private running = false;
  private gain: GainNode | null = null;

  /** Whether the metronome is clicking. */
  get isRunning(): boolean {
    return this.running;
  }

  /** The tempo the metronome keeps, in beats a minute. */
  get tempo(): number {
    return this.beatsPerMinute;
  }

  /** Change the tempo. */
  setTempo(bpm: number): void {
    this.beatsPerMinute = Math.max(30, Math.min(300, bpm));
  }

  /** Start the metronome. */
  async start(): Promise<void> {
    if (this.running) return;
    if (typeof AudioContext === "undefined") return;
    if (!this.context) {
      this.context = new AudioContext();
      this.gain = this.context.createGain();
      this.gain.gain.value = 0.5;
      this.gain.connect(this.context.destination);
    }
    if (this.context.state === "suspended") await this.context.resume();
    this.running = true;
    this.nextBeat = this.context.currentTime + 0.1;
    this.beat = 0;
    this.timer = setInterval(() => this.schedule(), TICK_INTERVAL_MS);
  }

  /** Stop the metronome. */
  stop(): void {
    this.running = false;
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  /** Schedule the clicks that are due. */
  private schedule(): void {
    const context = this.context;
    if (!context) return;
    const secondsPerBeat = 60 / this.beatsPerMinute;
    while (this.nextBeat < context.currentTime + LOOK_AHEAD_SECONDS) {
      this.click(this.nextBeat, this.beat % 4 === 0);
      this.nextBeat += secondsPerBeat;
      this.beat += 1;
    }
  }

  /** One click of the metronome. */
  private click(at: number, accent: boolean): void {
    const context = this.context;
    const gain = this.gain;
    if (!context || !gain) return;
    const oscillator = context.createOscillator();
    oscillator.type = "square";
    oscillator.frequency.value = accent ? 1600 : 1100;
    const envelope = context.createGain();
    envelope.gain.setValueAtTime(0.0001, at);
    envelope.gain.exponentialRampToValueAtTime(accent ? 0.6 : 0.35, at + 0.002);
    envelope.gain.exponentialRampToValueAtTime(0.0001, at + 0.05);
    oscillator.connect(envelope);
    envelope.connect(gain);
    oscillator.start(at);
    oscillator.stop(at + 0.06);
  }

  /** Let the metronome go. */
  dispose(): void {
    this.stop();
    if (this.context) {
      void this.context.close();
      this.context = null;
      this.gain = null;
    }
  }
}
