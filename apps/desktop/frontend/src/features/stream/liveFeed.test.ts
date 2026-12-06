/**
 * Tests for the live feed.
 *
 * A stream that is still being written is served without a length, and a
 * player that is given such a resource treats it as a live broadcast: it
 * plays at one speed and no other. The feed hands the bytes to the player
 * itself, which gives the video a length of its own.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  canFeedLiveStream,
  LIVE_AUDIO_MIME_TYPES,
  LIVE_MIME_TYPES,
  startLiveFeed,
} from "@/features/stream/liveFeed";

/** A source buffer that remembers what it was given. */
class FakeSourceBuffer {
  mode = "";
  readonly appended: Uint8Array[] = [];
  private readonly handlers = new Map<string, ((event: unknown) => void)[]>();

  addEventListener(type: string, handler: (event: unknown) => void) {
    const list = this.handlers.get(type) ?? [];
    list.push(handler);
    this.handlers.set(type, list);
  }

  removeEventListener(type: string, handler: (event: unknown) => void) {
    const list = this.handlers.get(type) ?? [];
    this.handlers.set(
      type,
      list.filter((entry) => entry !== handler),
    );
  }

  appendBuffer(chunk: Uint8Array) {
    this.appended.push(chunk);
    this.emit("updateend");
  }

  emit(type: string) {
    for (const handler of this.handlers.get(type) ?? []) handler({ type });
  }
}

/** A media source that hands out one source buffer. */
class FakeMediaSource {
  static isTypeSupported = vi.fn((_type: string) => true);

  static instances = 0;

  readonly buffer = new FakeSourceBuffer();
  ended = false;
  readonly objectUrl = `blob:fake-${FakeMediaSource.instances}`;
  private readonly handlers = new Map<string, ((event: unknown) => void)[]>();

  constructor() {
    FakeMediaSource.instances += 1;
  }

  addEventListener(type: string, handler: (event: unknown) => void) {
    const list = this.handlers.get(type) ?? [];
    list.push(handler);
    this.handlers.set(type, list);
  }

  removeEventListener(type: string, handler: (event: unknown) => void) {
    const list = this.handlers.get(type) ?? [];
    this.handlers.set(
      type,
      list.filter((entry) => entry !== handler),
    );
  }

  addSourceBuffer() {
    return this.buffer;
  }

  endOfStream() {
    this.ended = true;
  }

  /** Let the player take the source, as a browser does. */
  open() {
    for (const handler of this.handlers.get("sourceopen") ?? []) {
      handler({ type: "sourceopen" });
    }
  }
}

/** A body that hands out the pieces it was given. */
function bodyOf(chunks: Uint8Array[]) {
  let index = 0;
  return {
    getReader() {
      return {
        read: async () => {
          if (index >= chunks.length) return { done: true, value: undefined };
          const value = chunks[index];
          index += 1;
          return { done: false, value };
        },
      };
    },
  };
}

describe("the live feed", () => {
  let created: FakeMediaSource | null = null;

  beforeEach(() => {
    created = null;
    FakeMediaSource.isTypeSupported.mockImplementation(() => true);
    vi.stubGlobal("MediaSource", FakeMediaSource);
    vi.stubGlobal("URL", {
      ...URL,
      createObjectURL: vi.fn((source: FakeMediaSource) => {
        created = source;
        return source.objectUrl;
      }),
      revokeObjectURL: vi.fn(),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("knows whether this web view can feed a media source", () => {
    expect(canFeedLiveStream()).toBe(true);
  });

  it("feeds the pieces of the stream to the player, in order", async () => {
    const pieces = [new Uint8Array([1, 2, 3]), new Uint8Array([4, 5])];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, body: bodyOf(pieces) })),
    );

    const feed = startLiveFeed("/api/v1/stream/one");
    expect(feed).not.toBeNull();

    const source = created as unknown as FakeMediaSource;
    source.open();
    await vi.waitFor(() => expect(source.buffer.appended.length).toBe(2));

    expect(source.buffer.appended[0]).toEqual(pieces[0]);
    expect(source.buffer.appended[1]).toEqual(pieces[1]);
    // The player is told that the stream has ended, so the video runs to
    // its end and the player can move on.
    await vi.waitFor(() => expect(source.ended).toBe(true));
  });

  it("uses a media type the web view supports", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, body: bodyOf([]) })),
    );
    FakeMediaSource.isTypeSupported.mockImplementation((type: string) =>
      type === LIVE_MIME_TYPES[1],
    );
    const feed = startLiveFeed("/api/v1/stream/one");
    (created as unknown as FakeMediaSource).open();

    expect(FakeMediaSource.isTypeSupported).toHaveBeenCalledWith(LIVE_MIME_TYPES[0]);
    expect(FakeMediaSource.isTypeSupported).toHaveBeenCalledWith(LIVE_MIME_TYPES[1]);
    expect(feed).not.toBeNull();
  });

  it("opens an audio-only feed as audio rather than as a video", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, body: bodyOf([]) })),
    );
    FakeMediaSource.isTypeSupported.mockImplementation((type: string) =>
      type === LIVE_AUDIO_MIME_TYPES[0],
    );

    const feed = startLiveFeed("/api/v1/stream/music", undefined, { audioOnly: true });
    (created as unknown as FakeMediaSource).open();

    expect(FakeMediaSource.isTypeSupported).toHaveBeenCalledWith(
      LIVE_AUDIO_MIME_TYPES[0],
    );
    expect(FakeMediaSource.isTypeSupported).not.toHaveBeenCalledWith(
      LIVE_MIME_TYPES[0],
    );
    expect(feed).not.toBeNull();
  });

  it("reports a failure when the stream cannot be fetched", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("the bridge is not there");
      }),
    );
    const onFailure = vi.fn();

    const feed = startLiveFeed("/api/v1/stream/one", onFailure);
    (created as unknown as FakeMediaSource).open();

    await vi.waitFor(() => expect(onFailure).toHaveBeenCalled());
    expect(feed).not.toBeNull();
  });

  it("reports a failure when the player refuses the pieces", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, body: bodyOf([new Uint8Array([1])]) })),
    );
    const onFailure = vi.fn();

    const feed = startLiveFeed("/api/v1/stream/one", onFailure);
    const source = created as unknown as FakeMediaSource;
    source.open();
    // The player refuses the piece it is given.
    source.buffer.appendBuffer = () => {
      throw new Error("the piece does not fit");
    };

    await vi.waitFor(() => expect(onFailure).toHaveBeenCalled());
    expect(feed).not.toBeNull();
  });

  it("gives up when this web view cannot feed a media source", () => {
    vi.stubGlobal("MediaSource", undefined);
    expect(canFeedLiveStream()).toBe(false);
    expect(startLiveFeed("/api/v1/stream/one")).toBeNull();
  });

  it("gives up when no media type is supported", () => {
    FakeMediaSource.isTypeSupported.mockImplementation(() => false);
    expect(startLiveFeed("/api/v1/stream/one")).toBeNull();
  });

  it("stops fetching when it is let go", async () => {
    const abort = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, body: bodyOf([]) })),
    );
    vi.stubGlobal("AbortController", class {
      signal = {};
      abort = abort;
    });

    const feed = startLiveFeed("/api/v1/stream/one");
    expect(feed).not.toBeNull();
    feed?.dispose();
    expect(abort).toHaveBeenCalled();
  });
});
