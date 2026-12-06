/**
 * Tests for the Stream screen.
 *
 * Two behaviours are pinned here, because both of them were reported as
 * broken:
 *
 * * a **playlist** can be played — its items are listed, one of them is
 *   loaded, and the player can move to the next and the previous item;
 * * changing the **quality** keeps the place in the video: the new stream
 *   is opened at the position the old one was at.
 */

import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { Stream } from "@/features/stream/Stream";

const api = vi.hoisted(() => ({
  discover: vi.fn(),
  searchSources: vi.fn(),
  discoverPlaylist: vi.fn(),
  discoverRelated: vi.fn(),
  openStream: vi.fn(),
  closeStream: vi.fn(),
  streamStatus: vi.fn(),
  createJob: vi.fn(),
  setNativeFullscreen: vi.fn(),
  nativePictureInPictureStatus: vi.fn(),
  setNativePictureInPicture: vi.fn(),
  setNativeMediaState: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({
  api,
  streamUrl: (path: string) => path,
}));

const VIDEO_URL = "https://example.test/watch?v=one";
const PLAYLIST_URL = "https://example.test/playlist?list=three";
const SEARCH_RESULT_URL = "https://www.youtube.com/watch?v=found";

const SEARCH_RESULT = {
  source_key: "found",
  title: "A YouTube search result",
  url: SEARCH_RESULT_URL,
  adapter_key: "youtube",
  creator: "A channel",
  description: "A description",
  duration: 300,
  thumbnail: null,
  upload_date: null,
  view_count: 100,
  available: true,
  live_status: "not_live",
};

const MEDIA = {
  source_key: "one",
  url: VIDEO_URL,
  title: "The first video",
  adapter_key: "generic",
  creator: "Someone",
  description: "A description",
  duration: 600,
  thumbnail: null,
  upload_date: null,
  is_playlist: false,
  playlist_count: null,
  webpage_url: VIDEO_URL,
  extractor: "Generic",
  formats: [
    {
      format_id: "18",
      kind: "VIDEO",
      container: "mp4",
      ext: "mp4",
      url: "https://example.test/18.mp4",
      width: 640,
      height: 360,
      fps: 30,
      vcodec: "avc1.42001E",
      acodec: "mp4a.40.2",
      abr: null,
      vbr: null,
      tbr: null,
      asr: null,
      language: null,
      filesize: 1_000_000,
      filesize_approx: null,
      protocol: "https",
      format_note: "360p",
      has_drm: false,
      quality_label: "360p",
      resolution: "640x360",
      extra: {},
    },
    {
      format_id: "22",
      kind: "VIDEO",
      container: "mp4",
      ext: "mp4",
      url: "https://example.test/22.mp4",
      width: 1280,
      height: 720,
      fps: 30,
      vcodec: "avc1.4D401F",
      acodec: "mp4a.40.2",
      abr: null,
      vbr: null,
      tbr: null,
      asr: null,
      language: null,
      filesize: 2_500_000,
      filesize_approx: null,
      protocol: "https",
      format_note: "720p",
      has_drm: false,
      quality_label: "720p",
      resolution: "1280x720",
      extra: {},
    },
    {
      format_id: "136",
      kind: "VIDEO_ONLY",
      container: "mp4",
      ext: "mp4",
      url: "https://example.test/136.mp4",
      width: 1920,
      height: 1080,
      fps: 30,
      vcodec: "avc1.640028",
      acodec: "none",
      abr: null,
      vbr: null,
      tbr: null,
      asr: null,
      language: null,
      filesize: 5_000_000,
      filesize_approx: null,
      protocol: "https",
      format_note: "1080p",
      has_drm: false,
      quality_label: "1080p",
      resolution: "1920x1080",
      extra: {},
    },
    {
      format_id: "140",
      kind: "AUDIO_ONLY",
      container: "m4a",
      ext: "m4a",
      url: "https://example.test/140.m4a",
      width: null,
      height: null,
      fps: null,
      vcodec: "none",
      acodec: "mp4a.40.2",
      abr: 130,
      vbr: null,
      tbr: null,
      asr: 44100,
      language: null,
      filesize: 1_000_000,
      filesize_approx: null,
      protocol: "https",
      format_note: "medium",
      has_drm: false,
      quality_label: "130 kbps audio",
      resolution: null,
      extra: {},
    },
  ],
  subtitles: {},
};

const PLAYLIST = {
  source_key: "three",
  title: "A playlist",
  url: PLAYLIST_URL,
  adapter_key: "generic",
  creator: null,
  thumbnail: null,
  description: null,
  entries: [
    {
      source_key: "one",
      ordinal: 0,
      title: "The first video",
      url: VIDEO_URL,
      duration: 600,
      thumbnail: null,
      creator: null,
      available: true,
      metadata: {},
    },
    {
      source_key: "two",
      ordinal: 1,
      title: "The second video",
      url: "https://example.test/watch?v=two",
      duration: 300,
      thumbnail: null,
      creator: null,
      available: true,
      metadata: {},
    },
  ],
};

/** A playback session that is ready to play. */
function session(overrides: Record<string, unknown> = {}) {
  return {
    session_id: "session-1",
    url: VIDEO_URL,
    title: "The first video",
    creator: null,
    thumbnail: null,
    duration: 600,
    mode: "live",
    status: "ready",
    error: null,
    percent: 0,
    format_id: "18",
    quality_label: "360p",
    ext: "mp4",
    content_type: "video/mp4",
    size_bytes: 100,
    start_seconds: 0,
    audio_enhance: null,
    audio_bitrate: null,
    audio_only: false,
    stream_path: "/api/v1/stream/session-1",
    created_at: 0,
    ...overrides,
  };
}

function installEngine() {
  api.discover.mockImplementation(async (url: string) => {
    if (url === PLAYLIST_URL) {
      return { kind: "playlist", playlist: PLAYLIST };
    }
    return { kind: "media", media: { ...MEDIA, url, title: url.includes("two") ? "The second video" : MEDIA.title } };
  });
  api.discoverPlaylist.mockResolvedValue({ playlist: PLAYLIST });
  api.searchSources.mockResolvedValue({ results: [] });
  api.openStream.mockResolvedValue({ session: session() });
  api.closeStream.mockResolvedValue({ ok: true, session_id: "session-1" });
  api.streamStatus.mockResolvedValue({ session: session() });
  api.createJob.mockResolvedValue({ job_id: "job-1", job: { id: "job-1" } });
  api.nativePictureInPictureStatus.mockResolvedValue({
    ok: true,
    supported: false,
    active: false,
  });
  api.setNativePictureInPicture.mockResolvedValue({
    ok: true,
    supported: false,
    active: false,
  });
  api.setNativeMediaState.mockResolvedValue({ ok: true });
}

/**
 * A watch link that carries a playlist, the way YouTube hands one out.
 *
 * The video itself is what the user asked for; the list beside it is what
 * lets the player move on to the next item.
 */
const WATCH_WITH_LIST = "https://www.youtube.com/watch?v=one&list=three&index=1";

function installEngineWithAPlaylistBesideTheVideo() {
  installEngine();
  api.discoverPlaylist.mockResolvedValue({
    playlist: {
      ...PLAYLIST,
      entries: [
        { ...PLAYLIST.entries[0], ordinal: 0 },
        { ...PLAYLIST.entries[1], ordinal: 1 },
      ],
    },
  });
}

/** The videos the source offers as a follow-up to a single video. */
const RELATED = {
  source_key: "related",
  title: "Up next",
  url: VIDEO_URL,
  adapter_key: "generic",
  creator: null,
  thumbnail: null,
  description: null,
  entries: [
    {
      source_key: "two",
      ordinal: 0,
      title: "The second video",
      url: "https://example.test/watch?v=two",
      duration: 300,
      thumbnail: null,
      creator: null,
      available: true,
      metadata: {},
    },
    {
      source_key: "three",
      ordinal: 1,
      title: "The third video",
      url: "https://example.test/watch?v=three",
      duration: 200,
      thumbnail: null,
      creator: null,
      available: true,
      metadata: {},
    },
  ],
};

/** Paste a URL and inspect it. */
async function inspect(target: string) {
  render(<Stream />);
  const input = await screen.findByLabelText(/source url/i);
  fireEvent.change(input, { target: { value: target } });
  fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
}

/** Run an integrated source search in the already-rendered Stream screen. */
async function searchSource(query = "lofi beats") {
  api.searchSources.mockResolvedValue({ results: [SEARCH_RESULT] });
  const input = screen.getByLabelText("Search YouTube");
  fireEvent.change(input, { target: { value: query } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  return screen.findByRole("button", {
    name: `Inspect ${SEARCH_RESULT.title}`,
  });
}

describe("the stream screen", () => {
  it("lists the items of a playlist and loads the first one", async () => {
    installEngine();
    await inspect(PLAYLIST_URL);

    // The title is shown twice: once in the list of items, and once in the
    // card that describes the item that is loaded.
    const first = await screen.findAllByText("The first video");
    expect(first.length).toBeGreaterThan(0);
    expect(screen.getByText("The second video")).toBeInTheDocument();

    // The first item is loaded and its formats are offered.
    await waitFor(() => expect(screen.getByText("1080p")).toBeInTheDocument());
  });

  it("searches without interrupting the active playback", async () => {
    installEngine();
    await inspect(VIDEO_URL);

    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await screen.findByLabelText("Seek");
    const video = document.querySelector("video") as HTMLVideoElement;

    await searchSource();

    expect(api.searchSources).toHaveBeenCalledWith("lofi beats", 20);
    expect(api.closeStream).not.toHaveBeenCalled();
    expect(api.openStream).toHaveBeenCalledTimes(1);
    expect(document.querySelector("video")).toBe(video);
  });

  it("inspects the exact search result without starting playback", async () => {
    installEngine();
    render(<Stream />);

    const result = await searchSource();
    fireEvent.click(result);

    await waitFor(() =>
      expect(api.discover).toHaveBeenCalledWith(SEARCH_RESULT_URL, {
        forPlayback: true,
      }),
    );
    expect(screen.getByLabelText(/source url/i)).toHaveValue(SEARCH_RESULT_URL);
    expect(api.openStream).not.toHaveBeenCalled();
  });

  it("plays another item of the playlist when it is picked", async () => {
    installEngine();
    await inspect(PLAYLIST_URL);

    await screen.findByText("The second video");
    fireEvent.click(screen.getByText("The second video"));

    await waitFor(() =>
      expect(api.discover).toHaveBeenCalledWith("https://example.test/watch?v=two", {
        forPlayback: true,
      }),
    );
  });

  it("offers the playback speed once the video is playing", async () => {
    installEngine();
    await inspect(VIDEO_URL);

    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    await screen.findByLabelText("Playback speed");
    fireEvent.click(screen.getByRole("button", { name: "Playback speed" }));
    const speeds = screen.getAllByRole("option").map((option) => option.textContent);
    expect(speeds).toContain("0.5×");
    expect(speeds).toContain("1.5×");
  });

  it("keeps the place in the video when the quality changes", async () => {
    installEngine();
    await inspect(VIDEO_URL);

    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    const video = await screen.findByLabelText("Seek");
    expect(video).toBeInTheDocument();

    // The player reports that it is five minutes into the video.
    const media = document.querySelector("video") as HTMLVideoElement;
    media.currentTime = 300;
    fireEvent.timeUpdate(media);

    // The user picks the other quality.
    fireEvent.click(screen.getByRole("button", { name: /1080p/ }));

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    const options = api.openStream.mock.calls[1][1];
    expect(options.formatId).toBe("136");
    expect(options.startSeconds).toBe(300);
  });

  it("plays the stream within the maximum quality the user picks", async () => {
    installEngine();
    await inspect(VIDEO_URL);

    await screen.findByText("1080p");

    // Without a bound the best combined stream is played.
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));
    expect(api.openStream.mock.calls[0][1].formatId).toBe("22");

    // The user lowers the bound: the video switches to the lower stream.
    fireEvent.change(screen.getByLabelText(/maximum quality/i), {
      target: { value: "360" },
    });

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    expect(api.openStream.mock.calls[1][1].formatId).toBe("18");
  });

  it("starts an Android stream inside the phone quality ceiling", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );

    try {
      installEngine();
      await inspect(VIDEO_URL);

      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));
      const options = api.openStream.mock.calls[0][1];
      expect(options.maxHeight).toBe(720);
      expect(options.formatId).toBe("22");
    } finally {
      userAgent.mockRestore();
    }
  });

  it("finds the playlist a watch link belongs to", async () => {
    installEngineWithAPlaylistBesideTheVideo();
    await inspect(WATCH_WITH_LIST);

    // The items of the list are shown, even though the URL is one video.
    await screen.findByText("The second video");
    expect(screen.getAllByText("The first video").length).toBeGreaterThan(0);
  });

  it("moves on to the next item when the video ends", async () => {
    installEngineWithAPlaylistBesideTheVideo();
    await inspect(WATCH_WITH_LIST);

    await screen.findByText("The second video");

    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    const media = (await screen.findByLabelText("Seek")) as HTMLInputElement;
    expect(media).toBeInTheDocument();

    // The video reaches its end: the next item of the list is loaded.
    const video = document.querySelector("video") as HTMLVideoElement;
    fireEvent.ended(video);

    await waitFor(() =>
      expect(api.discover).toHaveBeenCalledWith("https://example.test/watch?v=two", {
        forPlayback: true,
      }),
    );
  });

  it("plays the next item itself, without waiting for the Play button", async () => {
    // The item that follows is **played**, not merely shown.
    //
    // Loading the item without playing it is what the player used to do: the
    // user had to reach for the Play button again after every video.
    installEngineWithAPlaylistBesideTheVideo();
    await inspect(WATCH_WITH_LIST);

    await screen.findByText("The second video");

    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await screen.findByLabelText("Seek");
    expect(api.openStream).toHaveBeenCalledTimes(1);

    const video = document.querySelector("video") as HTMLVideoElement;
    fireEvent.ended(video);

    // The next item is opened as a session of its own — which is what
    // playing it means.
    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    expect(api.openStream.mock.calls[1][0]).toBe("https://example.test/watch?v=two");
  });

  it("asks the source for the videos that follow a single one", async () => {
    // A video that is not part of a playlist is given the source's own list.
    installEngine();
    // The source does not know a playlist for this video.
    api.discoverPlaylist.mockResolvedValue({
      playlist: { ...PLAYLIST, entries: [PLAYLIST.entries[0]] },
    });
    api.discoverRelated.mockResolvedValue({ playlist: RELATED });

    await inspect(VIDEO_URL);

    await waitFor(() => expect(api.discoverRelated).toHaveBeenCalledWith(VIDEO_URL));
    await screen.findByText("The third video");
  });

  it("plays a related video when the single video ends", async () => {
    // The single video moves on to a related one by itself.
    installEngine();
    api.discoverPlaylist.mockResolvedValue({
      playlist: { ...PLAYLIST, entries: [PLAYLIST.entries[0]] },
    });
    api.discoverRelated.mockResolvedValue({ playlist: RELATED });

    await inspect(VIDEO_URL);

    await screen.findByText("The third video");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await screen.findByLabelText("Seek");

    const video = document.querySelector("video") as HTMLVideoElement;
    fireEvent.ended(video);

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    expect(api.openStream.mock.calls[1][0]).toBe("https://example.test/watch?v=two");
  });

  it("keeps the same media element when it moves on to the next video", async () => {
    // The player is **not** taken off the screen while the next video is
    // being opened.
    //
    // A media element that the user has started once may carry on by
    // itself; a new one has to be started by the user again. Replacing the
    // element therefore stops the next video from starting on its own — and
    // it also throws away the media that is being fed to the player, which
    // leaves the picture hanging in the middle of the video.
    installEngineWithAPlaylistBesideTheVideo();
    await inspect(WATCH_WITH_LIST);

    await screen.findByText("The second video");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await screen.findByLabelText("Seek");

    const before = document.querySelector("video") as HTMLVideoElement;
    fireEvent.ended(before);

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    const after = document.querySelector("video") as HTMLVideoElement;
    expect(after).toBe(before);
  });

  it("plays the item the previous and next buttons point at", async () => {
    // Stepping through the list plays the item, rather than only loading it.
    installEngineWithAPlaylistBesideTheVideo();
    await inspect(WATCH_WITH_LIST);

    await screen.findByText("The second video");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await screen.findByLabelText("Seek");

    // The next button plays the next item.
    fireEvent.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(2));
    expect(api.openStream.mock.calls[1][0]).toBe("https://example.test/watch?v=two");
  });

  it("asks for the enhanced audio when the user asks for it", async () => {
    // The sound may be levelled and carried at a higher rate.
    installEngine();
    await inspect(VIDEO_URL);

    await screen.findByText("1080p");

    // The user asks for the sound to be levelled.
    fireEvent.click(screen.getByLabelText(/enhance the audio/i));
    fireEvent.change(screen.getByLabelText(/audio quality/i), {
      target: { value: "320" },
    });

    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    await waitFor(() => expect(api.openStream).toHaveBeenCalled());
    const options = api.openStream.mock.calls[0][1];
    expect(options.audioEnhance).toBe("normalise");
    expect(options.audioBitrate).toBe("320");
  });

  it("offers the four playback options in a phone-safe responsive grid", async () => {
    installEngine();
    render(<Stream />);

    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByRole("heading", { name: "The first video" });

    const group = await screen.findByRole("group", { name: "Playback options" });
    expect(group).toHaveClass("grid", "grid-cols-1", "sm:grid-cols-2");
    expect(
      screen.getByRole("checkbox", { name: "Background playback" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Picture-in-Picture" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Music only" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Auto play next" }),
    ).toBeInTheDocument();
  });

  it("opens an audio-only session when Music only is checked", async () => {
    installEngine();
    render(<Stream />);

    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByRole("heading", { name: "The first video" });

    fireEvent.click(screen.getByRole("checkbox", { name: "Music only" }));
    fireEvent.click(screen.getByRole("button", { name: /play music/i }));

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));
    const options = api.openStream.mock.calls[0][1];
    expect(options.audioOnly).toBe(true);
    expect(options.formatId).toBeUndefined();
  });

  it("saves the selected audio track without a video stream", async () => {
    installEngine();
    render(<Stream />);

    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByRole("heading", { name: "The first video" });

    fireEvent.click(screen.getByRole("checkbox", { name: "Music only" }));
    fireEvent.click(screen.getByRole("button", { name: /save music/i }));

    await waitFor(() => expect(api.createJob).toHaveBeenCalledTimes(1));
    const [config] = api.createJob.mock.calls[0];
    expect(config.video_format_id).toBeNull();
    expect(config.audio_format_id).toBe("140");
    expect(config.processing_mode).toBe("AUDIO_EXTRACT");
    expect(config.custom_format).toBe("140");
  });

  it("offers background playback as a checkbox beside Stop", async () => {
    installEngine();
    const onBackgroundPlaybackChange = vi.fn();
    render(
      <Stream onBackgroundPlaybackChange={onBackgroundPlaybackChange} />,
    );

    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    const control = await screen.findByRole("checkbox", {
      name: "Background playback",
    });
    expect(control).toBeChecked();
    fireEvent.click(control);

    expect(onBackgroundPlaybackChange).toHaveBeenCalledWith(false);
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("uses the Picture-in-Picture checkbox to enter and leave the native window", async () => {
    installEngine();
    const originalEnabled = Object.getOwnPropertyDescriptor(
      document,
      "pictureInPictureEnabled",
    );
    const originalElement = Object.getOwnPropertyDescriptor(
      document,
      "pictureInPictureElement",
    );
    const originalExit = Object.getOwnPropertyDescriptor(
      document,
      "exitPictureInPicture",
    );
    const originalRequest = Object.getOwnPropertyDescriptor(
      HTMLVideoElement.prototype,
      "requestPictureInPicture",
    );
    const onPictureInPictureChange = vi.fn();

    const request = vi.fn(async function (this: HTMLVideoElement) {
      Object.defineProperty(document, "pictureInPictureElement", {
        configurable: true,
        writable: true,
        value: this,
      });
      this.dispatchEvent(new Event("enterpictureinpicture"));
      return {} as PictureInPictureWindow;
    });
    const exit = vi.fn(async function (this: Document) {
      const video = document.pictureInPictureElement;
      Object.defineProperty(document, "pictureInPictureElement", {
        configurable: true,
        writable: true,
        value: null,
      });
      if (video) video.dispatchEvent(new Event("leavepictureinpicture"));
    });

    try {
      Object.defineProperty(document, "pictureInPictureEnabled", {
        configurable: true,
        value: true,
      });
      Object.defineProperty(document, "pictureInPictureElement", {
        configurable: true,
        writable: true,
        value: null,
      });
      Object.defineProperty(document, "exitPictureInPicture", {
        configurable: true,
        writable: true,
        value: exit,
      });
      Object.defineProperty(HTMLVideoElement.prototype, "requestPictureInPicture", {
        configurable: true,
        writable: true,
        value: request,
      });

      render(
        <Stream onPictureInPictureChange={onPictureInPictureChange} />,
      );

      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      const control = await screen.findByRole("checkbox", {
        name: "Picture-in-Picture",
      });
      await waitFor(() => expect(control).toBeEnabled());
      fireEvent.click(control);

      await waitFor(() => expect(control).toBeChecked());
      expect(request).toHaveBeenCalledTimes(1);
      expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true);

      fireEvent.click(control);
      await waitFor(() => expect(control).not.toBeChecked());
      expect(exit).toHaveBeenCalledTimes(1);
      expect(onPictureInPictureChange).toHaveBeenLastCalledWith(false);
    } finally {
      if (originalEnabled) {
        Object.defineProperty(document, "pictureInPictureEnabled", originalEnabled);
      } else {
        Reflect.deleteProperty(document, "pictureInPictureEnabled");
      }
      if (originalElement) {
        Object.defineProperty(document, "pictureInPictureElement", originalElement);
      } else {
        Reflect.deleteProperty(document, "pictureInPictureElement");
      }
      if (originalExit) {
        Object.defineProperty(document, "exitPictureInPicture", originalExit);
      } else {
        Reflect.deleteProperty(document, "exitPictureInPicture");
      }
      if (originalRequest) {
        Object.defineProperty(
          HTMLVideoElement.prototype,
          "requestPictureInPicture",
          originalRequest,
        );
      } else {
        delete (HTMLVideoElement.prototype as Partial<HTMLVideoElement>)
          .requestPictureInPicture;
      }
    }
  });

  it("passes the playback session to Android's media-state report", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    installEngine();
    api.nativePictureInPictureStatus.mockResolvedValue({
      ok: true,
      supported: false,
      active: false,
    });
    api.setNativeMediaState.mockResolvedValue({ ok: true });

    try {
      render(<Stream />);

      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      await waitFor(() => expect(document.querySelector("video")).not.toBeNull());
      const video = document.querySelector("video") as HTMLVideoElement;
      fireEvent.play(video);

      await waitFor(() =>
        expect(api.setNativeMediaState).toHaveBeenCalledWith(
          "playing",
          "The first video",
          "session-1",
          expect.anything(),
        ),
      );
    } finally {
      api.setNativeMediaState.mockReset();
      api.nativePictureInPictureStatus.mockReset();
      userAgent.mockRestore();
    }
  });

  it("closes a session that finishes opening after the screen goes away", async () => {
    installEngine();
    let resolveOpen: ((value: { session: ReturnType<typeof session> }) => void) | null =
      null;
    api.openStream.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveOpen = resolve;
        }),
    );

    const view = render(<Stream />);
    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));

    view.unmount();
    await act(async () => {
      resolveOpen?.({ session: session() });
    });

    await waitFor(() =>
      expect(api.closeStream).toHaveBeenCalledWith("session-1"),
    );
  });

  it("shows the preparation percentage while a stream is being built", async () => {
    installEngine();
    api.openStream.mockResolvedValue({
      session: session({ status: "preparing", percent: 42.5 }),
    });
    api.streamStatus.mockResolvedValue({
      session: session({ status: "preparing", percent: 42.5 }),
    });

    render(<Stream />);
    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("1080p");

    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));
    expect(screen.getByText("43%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Progress" })).toHaveAttribute(
      "aria-valuenow",
      "43",
    );
  });

  it("shows a media playback failure in the player card", async () => {
    const originalMediaError = globalThis.MediaError;
    Object.defineProperty(globalThis, "MediaError", {
      configurable: true,
      writable: true,
      value: {
        MEDIA_ERR_SRC_NOT_SUPPORTED: 4,
        MEDIA_ERR_DECODE: 3,
      },
    });
    try {
      installEngine();
      render(<Stream />);
      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      await screen.findByLabelText("Seek");
      const video = document.querySelector("video") as HTMLVideoElement;
      Object.defineProperty(video, "error", {
        configurable: true,
        value: { code: 4 },
      });
      fireEvent.error(video);

      expect(screen.getByText("Playback failed")).toBeInTheDocument();
      expect(
        screen.getByText("This quality cannot be played back here. Pick another quality."),
      ).toBeInTheDocument();
    } finally {
      if (originalMediaError) {
        Object.defineProperty(globalThis, "MediaError", {
          configurable: true,
          writable: true,
          value: originalMediaError,
        });
      } else {
        Reflect.deleteProperty(globalThis, "MediaError");
      }
    }
  });

  it("ignores the transient empty media error emitted by Chromium 37", async () => {
    installEngine();
    render(<Stream />);
    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("1080p");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    await screen.findByLabelText("Seek");
    const video = document.querySelector("video") as HTMLVideoElement;
    expect(video.error).toBeFalsy();
    fireEvent.error(video);

    expect(screen.queryByText("Playback failed")).not.toBeInTheDocument();
  });

  it("checks a preparing session one status request at a time", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      installEngine();
      api.openStream.mockResolvedValue({
        session: session({ status: "preparing" }),
      });
      let inFlight = 0;
      let maximumInFlight = 0;
      const firstSignal: { current: AbortSignal | null } = { current: null };
      api.streamStatus.mockImplementation(
        (_sessionId: string, signal?: AbortSignal) => {
          inFlight += 1;
          maximumInFlight = Math.max(maximumInFlight, inFlight);
          const callNumber = api.streamStatus.mock.calls.length;
          return new Promise((resolve, reject) => {
            const finish = () => {
              inFlight -= 1;
            };
            signal?.addEventListener(
              "abort",
              () => {
                finish();
                reject(new Error("status request cancelled"));
              },
              { once: true },
            );
            if (callNumber === 1) {
              firstSignal.current = signal ?? null;
              return;
            }
            finish();
            resolve({ session: session({ status: "preparing" }) });
          });
        },
      );

      render(<Stream />);
      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      await waitFor(() => expect(api.streamStatus).toHaveBeenCalledTimes(1));

      // Several polling intervals pass while the first request is still in
      // flight. A second request must not overlap it.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000);
      });
      expect(api.streamStatus).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_701);
      });
      expect(api.streamStatus).toHaveBeenCalledTimes(2);
      expect(firstSignal.current?.aborted).toBe(true);
      expect(maximumInFlight).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("ends preparation after three consecutive status failures", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      installEngine();
      api.openStream.mockResolvedValue({
        session: session({ status: "preparing" }),
      });
      api.streamStatus.mockRejectedValue(new Error("status unavailable"));

      render(<Stream />);
      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

      await waitFor(() => expect(api.streamStatus).toHaveBeenCalledTimes(1));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2_000);
      });

      expect(api.streamStatus).toHaveBeenCalledTimes(3);
      expect(api.closeStream).toHaveBeenCalledWith("session-1");
      expect(
        screen.getByText(/could not check whether the stream was ready after three attempts/i),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("closes a session that arrives after the open request times out", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      installEngine();
      let resolveOpen:
        | ((value: { session: ReturnType<typeof session> }) => void)
        | null = null;
      api.openStream.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveOpen = resolve;
          }),
      );

      render(<Stream />);
      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");
      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
      await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(90_001);
      });
      expect(
        screen.getByText(/playback session could not be opened within ninety seconds/i),
      ).toBeInTheDocument();

      await act(async () => {
        resolveOpen?.({ session: session({ session_id: "late-session" }) });
      });
      await waitFor(() => expect(api.closeStream).toHaveBeenCalledWith("late-session"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps one preparation deadline while status updates arrive", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      installEngine();
      api.openStream.mockResolvedValue({
        session: session({ status: "preparing" }),
      });
      api.streamStatus.mockImplementation(async () => ({
        session: session({ status: "preparing" }),
      }));

      render(<Stream />);
      const input = await screen.findByLabelText(/source url/i);
      fireEvent.change(input, { target: { value: VIDEO_URL } });
      fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
      await screen.findByText("1080p");

      fireEvent.click(screen.getByRole("button", { name: /^play$/i }));
      await waitFor(() => expect(api.openStream).toHaveBeenCalledTimes(1));

      // Each status answer is a new session object.  It must not replace the
      // poll timer and its original three-minute deadline.  Advancing by
      // the whole timeout at once exercises the deadline without waiting
      // through hundreds of individual polling ticks.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(180_001);
      });

      await waitFor(() =>
        expect(api.closeStream).toHaveBeenCalledWith("session-1"),
      );
      expect(
        screen.getByText(/still preparing after three minutes/i),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows that background playback is already off", async () => {
    installEngine();
    render(
      <Stream
        backgroundPlayback={false}
        onBackgroundPlaybackChange={vi.fn()}
      />,
    );

    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("1080p");

    const control = await screen.findByRole("checkbox", {
      name: "Background playback",
    });
    expect(control).not.toBeChecked();
  });
});
