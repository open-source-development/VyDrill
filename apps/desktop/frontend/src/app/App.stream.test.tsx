/**
 * Integration test for the fault that stopped Stream playback whenever the
 * user changed tabs and left an empty Stream screen on return.
 *
 * Unlike the shell tests, this file uses the real Stream component. It
 * therefore proves that navigation keeps the same media element and engine
 * session rather than merely keeping a mocked wrapper alive.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { App } from "@/app/App";
import { ThemeProvider } from "@/themes/ThemeProvider";

const api = vi.hoisted(() => ({
  status: vi.fn(async () => null),
  discover: vi.fn(),
  searchSources: vi.fn(),
  discoverPlaylist: vi.fn(),
  discoverRelated: vi.fn(),
  openStream: vi.fn(),
  closeStream: vi.fn(),
  streamStatus: vi.fn(),
  createJob: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({
  api,
  streamUrl: (path: string) => path,
}));

const VIDEO_URL = "https://example.test/watch?v=one";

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
  ],
  subtitles: {},
};

const SESSION = {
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
  stream_path: "/api/v1/stream/session-1",
  created_at: 0,
};

describe("the Stream screen across navigation", () => {
  it("keeps the same video and session, and does not come back blank", async () => {
    api.discover.mockResolvedValue({ kind: "media", media: MEDIA });
    api.discoverPlaylist.mockResolvedValue({ playlist: null });
    api.discoverRelated.mockResolvedValue({ playlist: null });
    api.openStream.mockResolvedValue({ session: SESSION });
    api.closeStream.mockResolvedValue({ ok: true, session_id: SESSION.session_id });
    api.streamStatus.mockResolvedValue({ session: SESSION });

    render(
      <ThemeProvider>
        <App />
      </ThemeProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: /^stream$/i }));
    const input = await screen.findByLabelText(/source url/i);
    fireEvent.change(input, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText("The first video");
    fireEvent.click(screen.getByRole("button", { name: /^play$/i }));

    await screen.findByLabelText("Seek");
    const video = document.querySelector("video") as HTMLVideoElement;
    expect(video).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^dashboard$/i }));
    expect(document.querySelector("video")).toBe(video);
    expect(api.closeStream).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /^stream$/i }));
    expect(document.querySelector("video")).toBe(video);
    expect(
      screen.getByRole("heading", { name: "The first video" }),
    ).toBeInTheDocument();
    await waitFor(() => expect(api.closeStream).not.toHaveBeenCalled());
  }, 15_000);
});
