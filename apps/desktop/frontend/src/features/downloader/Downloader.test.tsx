/**
 * Tests for the Downloader screen's folder handling.
 *
 * A single video must not have to be told where to go every single time:
 * the folder the user names becomes the default one, and the operating
 * system's own Downloads folder is where it starts.
 */

import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { Downloader } from "@/features/downloader/Downloader";
import type { Settings } from "@/types";

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  listProfiles: vi.fn(),
  capabilities: vi.fn(),
  discover: vi.fn(),
  createJob: vi.fn(),
  updateSettings: vi.fn(),
  selectDirectory: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({ api }));

const SYSTEM_DOWNLOADS = "/home/person/Downloads";

function settings(overrides: Partial<Settings> = {}): Settings {
  return {
    theme: "dark",
    output_dir: SYSTEM_DOWNLOADS,
    default_output_dir: SYSTEM_DOWNLOADS,
    download_concurrency: 2,
    transcode_concurrency: 1,
    filename_template: "{title}.{ext}",
    collision_policy: "auto-number",
    notifications: true,
    confirm_before_delete: true,
    bandwidth_limit: null,
    user_ffmpeg_path: null,
    user_ffprobe_path: null,
    user_javascript_path: null,
    proxy: null,
    cookies_from_browser: null,
    embed_metadata: false,
    embed_thumbnail: false,
    write_subtitles: false,
    subtitle_languages: [],
    telemetry: false,
    ...overrides,
  };
}

const MEDIA = {
  source_key: "one",
  url: "https://example.test/watch?v=one",
  title: "A video",
  adapter_key: "generic",
  creator: "Someone",
  description: "A description",
  duration: 600,
  thumbnail: null,
  upload_date: null,
  is_playlist: false,
  playlist_count: null,
  webpage_url: "https://example.test/watch?v=one",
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
};

/** Look at a video, so the screen shows the form that names the folder. */
async function inspectTheVideo() {
  const urlInput = await screen.findByLabelText("Source URL");
  fireEvent.change(urlInput, { target: { value: MEDIA.url } });
  fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
  await screen.findByText("A video");
}

describe("the Downloader screen's folder", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getSettings.mockResolvedValue({ settings: settings() });
    api.listProfiles.mockResolvedValue({ profiles: [] });
    api.capabilities.mockResolvedValue({
      audio_formats: {},
      video_containers: [{ key: "mp4", label: "MP4" }],
      video_codecs: [],
    });
    api.discover.mockResolvedValue({ kind: "media", media: MEDIA });
    api.createJob.mockResolvedValue({ job_id: "job-1", job: { id: "job-1" } });
    api.updateSettings.mockImplementation(async (patch: Partial<Settings>) => ({
      settings: settings({ ...patch }),
    }));
  });

  it("starts in the operating system's own Downloads folder", async () => {
    render(<Downloader />);

    await inspectTheVideo();

    const input = screen.getByPlaceholderText("/path/to/downloads");

    await waitFor(() => expect(input).toHaveValue(SYSTEM_DOWNLOADS));
  });

  it("remembers the folder the user browses to", async () => {
    api.selectDirectory.mockResolvedValue({ path: "/home/person/Videos" });
    render(<Downloader />);

    await inspectTheVideo();

    fireEvent.click(screen.getByRole("button", { name: /browse/i }));

    await waitFor(() =>
      expect(api.updateSettings).toHaveBeenCalledWith({ output_dir: "/home/person/Videos" }),
    );
    await waitFor(() =>
      expect(screen.getByPlaceholderText("/path/to/downloads")).toHaveValue(
        "/home/person/Videos",
      ),
    );
  });

  it("remembers the folder a download was sent to", async () => {
    render(<Downloader />);

    await inspectTheVideo();

    const outputInput = screen.getByPlaceholderText("/path/to/downloads");
    fireEvent.change(outputInput, { target: { value: "/home/person/Movies" } });

    const enqueue = screen.getByRole("button", { name: /add to queue/i });
    await waitFor(() => expect(enqueue).not.toBeDisabled());
    fireEvent.click(enqueue);

    // The folder the download was told to use becomes the default one, so
    // the next single download goes there without being asked.
    await waitFor(() =>
      expect(api.updateSettings).toHaveBeenCalledWith({ output_dir: "/home/person/Movies" }),
    );
  });
});
