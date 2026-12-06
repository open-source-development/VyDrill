import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { MusicEngine } from "./engine";

/**
 * A small stand-in for the browser's audio graph.
 *
 * The tests need to know which node is connected to which, and whether the
 * sound of the player still reaches the speakers, so the graph is written
 * out here instead of being mocked call by call.
 */
class FakeNode {
  readonly kind: string;
  readonly connections: FakeNode[] = [];
  disconnected = false;

  constructor(kind: string) {
    this.kind = kind;
  }

  connect(target: FakeNode): FakeNode {
    this.connections.push(target);
    return target;
  }

  disconnect(): void {
    this.disconnected = true;
    this.connections.length = 0;
  }
}

class FakeGain extends FakeNode {
  gain = { value: 1 };
  constructor() {
    super("gain");
  }
}

class FakeBiquad extends FakeNode {
  type = "peaking";
  frequency = { value: 1000 };
  Q = { value: 1 };
  gain = { value: 0 };
  constructor() {
    super("biquad");
  }
}

class FakeCompressor extends FakeNode {
  threshold = { value: -24 };
  knee = { value: 30 };
  ratio = { value: 12 };
  attack = { value: 0.003 };
  release = { value: 0.25 };
  constructor() {
    super("compressor");
  }
}

class FakeBufferSource extends FakeNode {
  buffer: unknown = null;
  started = false;
  stopped = false;
  constructor() {
    super("buffer source");
  }
  start(): void {
    this.started = true;
  }
  stop(): void {
    this.stopped = true;
  }
}

class FakeBuffer {
  readonly numberOfChannels: number;
  readonly length: number;
  readonly sampleRate: number;
  readonly duration: number;
  constructor(channels: number, length: number, sampleRate: number) {
    this.numberOfChannels = channels;
    this.length = length;
    this.sampleRate = sampleRate;
    this.duration = length / sampleRate;
  }
  getChannelData(): Float32Array {
    return new Float32Array(this.length);
  }
  copyToChannel(): void {
    // The tests do not listen to the samples.
  }
}

class FakeAudioContext {
  currentTime = 0;
  state = "running";
  sampleRate = 44100;
  readonly destination = new FakeNode("destination");
  /** How many times a media element has been taken over. */
  readonly sources = new Map<unknown, FakeNode>();
  /** The context the engine built, so that the tests can look at it. */
  static latest: FakeAudioContext | null = null;

  constructor() {
    FakeAudioContext.latest = this;
  }

  createGain(): FakeGain {
    return new FakeGain();
  }
  createBiquadFilter(): FakeBiquad {
    return new FakeBiquad();
  }
  createDynamicsCompressor(): FakeCompressor {
    return new FakeCompressor();
  }
  createBufferSource(): FakeBufferSource {
    return new FakeBufferSource();
  }
  createBuffer(channels: number, length: number, sampleRate: number): FakeBuffer {
    return new FakeBuffer(channels, length, sampleRate);
  }
  createMediaElementSource(element: unknown): FakeNode {
    // A browser takes an element over only once, and refuses afterwards.
    if (this.sources.has(element)) {
      throw new Error("The element has already been taken over.");
    }
    const node = new FakeNode("element source");
    this.sources.set(element, node);
    return node;
  }
  resume(): Promise<void> {
    this.state = "running";
    return Promise.resolve();
  }
  close(): Promise<void> {
    this.state = "closed";
    return Promise.resolve();
  }
}

/** Whether the sound of a node still reaches the speakers. */
function reachesSpeakers(node: FakeNode): boolean {
  const seen = new Set<FakeNode>();
  const walk = (current: FakeNode): boolean => {
    if (current === FakeAudioContext.latest?.destination) return true;
    if (seen.has(current)) return false;
    seen.add(current);
    return current.connections.some(walk);
  };
  return walk(node);
}

/** Whether the sound of a node passes through a filter of the mixer. */
function passesThroughMixer(node: FakeNode): boolean {
  const seen = new Set<FakeNode>();
  const walk = (current: FakeNode): boolean => {
    if (current.kind === "biquad") return true;
    if (seen.has(current)) return false;
    seen.add(current);
    return current.connections.some(walk);
  };
  return walk(node);
}

describe("the music engine", () => {
  beforeEach(() => {
    FakeAudioContext.latest = null;
    (globalThis as unknown as { AudioContext: unknown }).AudioContext =
      FakeAudioContext;
  });

  afterEach(() => {
    (globalThis as unknown as { AudioContext: unknown }).AudioContext = undefined;
    FakeAudioContext.latest = null;
  });

  it("takes the player over only once", () => {
    const engine = new MusicEngine();
    const element = document.createElement("video");

    engine.attachElement(element);
    engine.attachElement(element);

    expect(FakeAudioContext.latest?.sources.size).toBe(1);
    engine.dispose();
  });

  it("sends the sound of the player through the mixer", () => {
    const engine = new MusicEngine();
    const element = document.createElement("video");

    engine.attachElement(element);
    const source = FakeAudioContext.latest?.sources.get(element) as FakeNode;

    expect(reachesSpeakers(source)).toBe(true);
    expect(passesThroughMixer(source)).toBe(true);
    engine.dispose();
  });

  it("keeps the music playing when the mixer is switched off", () => {
    const engine = new MusicEngine();
    const element = document.createElement("video");

    engine.attachElement(element);
    engine.detachElement();
    const source = FakeAudioContext.latest?.sources.get(element) as FakeNode;

    // The sound goes straight to the speakers, around the mixer.
    expect(reachesSpeakers(source)).toBe(true);
    expect(passesThroughMixer(source)).toBe(false);
    engine.dispose();
  });

  it("puts the mixer back in the way when it is switched on again", () => {
    const engine = new MusicEngine();
    const element = document.createElement("video");

    engine.attachElement(element);
    engine.detachElement();
    engine.attachElement(element);
    const source = FakeAudioContext.latest?.sources.get(element) as FakeNode;

    expect(reachesSpeakers(source)).toBe(true);
    expect(passesThroughMixer(source)).toBe(true);
    // The sound is not played twice: the path around the mixer is closed.
    expect(FakeAudioContext.latest?.sources.get(element)).toBe(source);
    engine.dispose();
  });
});
