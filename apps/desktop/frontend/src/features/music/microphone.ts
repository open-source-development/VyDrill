/**
 * Listening to the voice.
 *
 * The vocal practice compares the note the learner sings with the note of
 * the melody.  The microphone is opened only when the practice is started,
 * and it is closed again as soon as it is not needed — a microphone that is
 * left open is a battery that is being spent for nothing.
 */

import { detectPitchSpectral, type DetectedPitch } from "./dsp/pitch";

/** How many samples are read from the microphone at a time. */
const FRAME_SIZE = 2048;

/** How often the microphone is read, in milliseconds. */
const READ_INTERVAL_MS = 100;

/** The listener of the voice. */
export class MicrophonePitch {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private analyser: AnalyserNode | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private samples: Float32Array<ArrayBuffer> | null = null;

  /** Whether this browser can open a microphone. */
  static get supported(): boolean {
    return (
      typeof navigator !== "undefined" &&
      typeof navigator.mediaDevices?.getUserMedia === "function"
    );
  }

  /** Whether the microphone is open. */
  get listening(): boolean {
    return this.analyser !== null;
  }

  /**
   * Open the microphone and report the note that is heard.
   *
   * The listener is called with the note that was heard, or with nothing
   * when the voice is silent.
   */
  async start(onPitch: (pitch: DetectedPitch | null) => void): Promise<void> {
    if (this.listening) return;
    if (!MicrophonePitch.supported) {
      throw new Error("This browser cannot open a microphone.");
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const context = new AudioContext();
    if (context.state === "suspended") await context.resume();
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = FRAME_SIZE;
    source.connect(analyser);

    this.stream = stream;
    this.context = context;
    this.analyser = analyser;
    this.samples = new Float32Array(analyser.fftSize);

    this.timer = setInterval(() => {
      const node = this.analyser;
      const buffer = this.samples;
      if (!node || !buffer) return;
      node.getFloatTimeDomainData(buffer);
      const pitch = detectPitchSpectral(buffer, context.sampleRate, 0.25);
      onPitch(pitch && pitch.clarity > 0.4 ? pitch : null);
    }, READ_INTERVAL_MS);
  }

  /** Close the microphone. */
  stop(): void {
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
    for (const track of this.stream?.getTracks() ?? []) track.stop();
    this.stream = null;
    this.analyser = null;
    this.samples = null;
    if (this.context) {
      void this.context.close();
      this.context = null;
    }
  }
}
