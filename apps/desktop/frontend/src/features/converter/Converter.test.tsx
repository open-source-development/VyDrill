/**
 * Tests for the Converter screen.
 *
 * Two mistakes are pinned here, because both of them made the converter look
 * broken:
 *
 * * a **codec** is not an **encoder** — the screen has to send the codec key
 *   the engine knows (``h264``), not the name of an encoder (``libx264``),
 *   or every transcode fails with "unknown video codec";
 * * only the containers and codecs the installed FFmpeg can really produce
 *   may be offered, and the output folder has to be choosable.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { Converter } from "@/features/converter/Converter";

const api = vi.hoisted(() => ({
  capabilities: vi.fn(),
  getSettings: vi.fn(),
  probe: vi.fn(),
  convert: vi.fn(),
  selectFile: vi.fn(),
  selectDirectory: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({ api }));

const PROBE = {
  path: "/home/user/Videos/Clip.mp4",
  duration: 120,
  size_bytes: 5_000_000,
  bit_rate: 1_200_000,
  format_name: "mov,mp4,m4a,3gp,3g2,mj2",
  width: 1920,
  height: 1080,
  video_streams: [{ codec_name: "h264", width: 1920, height: 1080, fps: "30", pix_fmt: "yuv420p" }],
  audio_streams: [{ codec_name: "aac", sample_rate: "44100", channels: 2 }],
  subtitle_streams: [],
  tags: {},
};

/** Answer the capability and settings commands with a plausible machine. */
function installEngine() {
  api.capabilities.mockResolvedValue({
    capabilities: { available: true, encoders: [], muxers: [], filters: [], counts: {} },
    audio_formats: {
      mp3: {
        encoders: ["libmp3lame"],
        encoder: "libmp3lame",
        muxer: "mp3",
        label: "MP3",
        bitrates: ["128", "192", "320"],
        default_bitrate: "320",
        max_bitrate: "320",
        lossless: false,
        note: "",
      },
      m4a: {
        encoders: ["aac"],
        encoder: "aac",
        muxer: "ipod",
        label: "M4A (AAC)",
        bitrates: ["128", "256"],
        default_bitrate: "256",
        max_bitrate: "256",
        lossless: false,
        note: "",
      },
    },
    video_containers: [
      {
        key: "mp4",
        label: "MP4",
        muxer: "mp4",
        muxers: ["mp4"],
        video_codecs: ["copy", "h264", "hevc"],
        audio_codecs: ["copy", "aac"],
        note: "The most compatible container.",
      },
      {
        key: "mkv",
        label: "MKV (Matroska)",
        muxer: "matroska",
        muxers: ["matroska"],
        video_codecs: ["copy", "h264", "hevc"],
        audio_codecs: ["copy", "aac"],
        note: "Accepts almost every codec.",
      },
    ],
    video_codecs: [
      {
        key: "copy",
        label: "Copy (no re-encode)",
        encoders: [],
        license: "n/a",
        note: "Keeps the source streams untouched.",
      },
      {
        key: "h264",
        label: "H.264 / AVC",
        encoders: ["libx264"],
        encoder: "libx264",
        license: "GPL",
        note: "The most compatible video codec.",
      },
      {
        key: "hevc",
        label: "H.265 / HEVC",
        encoders: ["libx265"],
        encoder: "libx265",
        license: "GPL",
        note: "Smaller files at the same quality.",
      },
    ],
    all_video_codecs: [],
    audio_codecs: [],
  });

  api.getSettings.mockResolvedValue({
    settings: {
      theme: "system",
      output_dir: "/home/user/Videos",
      download_concurrency: 2,
      transcode_concurrency: 1,
      filename_template: "{title}.{ext}",
      collision_policy: "ask",
      notifications: true,
      confirm_before_delete: true,
      bandwidth_limit: null,
      user_ffmpeg_path: null,
      user_ffprobe_path: null,
      user_javascript_path: null,
      proxy: null,
      cookies_from_browser: null,
      embed_metadata: true,
      embed_thumbnail: false,
      write_subtitles: false,
      subtitle_languages: [],
      telemetry: false,
    },
  });

  api.probe.mockResolvedValue({ probe: PROBE });
  api.convert.mockResolvedValue({ job_id: "job-1", job: { id: "job-1" } });
  api.selectFile.mockResolvedValue({ path: null, cancelled: true });
  api.selectDirectory.mockResolvedValue({ path: "/home/user/Out", cancelled: false });
}

/** Inspect the source file, so the conversion options appear. */
async function inspectSource() {
  render(<Converter />);
  const input = await screen.findByLabelText("Local file path");
  fireEvent.change(input, { target: { value: PROBE.path } });
  fireEvent.click(screen.getByRole("button", { name: "Inspect" }));
  await screen.findByText("Source details");
}

describe("the converter screen", () => {
  it("offers the containers the installed FFmpeg can write", async () => {
    installEngine();
    await inspectSource();

    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const containerSelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "mp4"),
    );
    expect(containerSelect).toBeDefined();

    const containers = Array.from(containerSelect!.options).map((option) => option.value);
    expect(containers).toContain("mp4");
    expect(containers).toContain("mkv");
    // A container this machine cannot write is never offered.
    expect(containers).not.toContain("flv");
  });

  it("sends the codec key the engine knows, not an encoder name", async () => {
    installEngine();
    await inspectSource();

    fireEvent.click(screen.getByRole("button", { name: /transcode/i }));

    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const codecSelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "h264"),
    );
    expect(codecSelect).toBeDefined();
    expect(codecSelect!.value).toBe("h264");

    fireEvent.click(screen.getByRole("button", { name: /add conversion to queue/i }));

    await waitFor(() => expect(api.convert).toHaveBeenCalled());
    const config = api.convert.mock.calls[0][1];
    expect(config.video_codec).toBe("h264");
    expect(config.processing_mode).toBe("TRANSCODE");
  });

  it("lets the user choose the output folder", async () => {
    installEngine();
    await inspectSource();

    fireEvent.click(screen.getByRole("button", { name: /choose folder/i }));

    await waitFor(() => expect(api.selectDirectory).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        (screen.getByPlaceholderText(/choose the folder/i) as HTMLInputElement).value,
      ).toBe("/home/user/Out"),
    );
  });

  it("says so when the remux target is the container the source already has", async () => {
    installEngine();
    await inspectSource();

    expect(screen.getByText(/already a MP4 file/i)).toBeInTheDocument();
  });

  it("offers the audio formats the machine can produce", async () => {
    installEngine();
    await inspectSource();

    fireEvent.click(screen.getByRole("button", { name: /extract audio/i }));

    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const audioSelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "mp3"),
    );
    expect(audioSelect).toBeDefined();
    const formats = Array.from(audioSelect!.options).map((option) => option.value);
    expect(formats).toContain("mp3");
    expect(formats).toContain("m4a");
  });

  it("refuses to turn an audio file into a video", async () => {
    installEngine();
    api.probe.mockResolvedValue({
      probe: {
        ...PROBE,
        path: "/home/user/Music/Song.mp3",
        format_name: "mp3",
        video_streams: [],
        audio_streams: [{ codec_name: "mp3", sample_rate: "44100", channels: 2 }],
      },
    });
    await inspectSource();

    // The video operations are refused: there is no picture to put in the
    // frame, and the result would only ever show a black screen.
    expect(screen.getByRole("button", { name: /remux/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /transcode/i })).toBeDisabled();

    // The audio operation is chosen instead.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /extract audio/i })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("can enhance the loudness of the extracted audio", async () => {    installEngine();
    await inspectSource();

    fireEvent.click(screen.getByRole("button", { name: /extract audio/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /enhance the audio/i }));

    fireEvent.click(screen.getByRole("button", { name: /add conversion to queue/i }));

    await waitFor(() => expect(api.convert).toHaveBeenCalled());
    const config = api.convert.mock.calls[0][1];
    expect(config.audio_enhance).toBe("normalise");
    expect(config.processing_mode).toBe("AUDIO_EXTRACT");
  });
});

describe("the converter screen and a copied video", () => {
  it("will not let the user resize a video that is copied untouched", async () => {
    installEngine();
    await inspectSource();

    fireEvent.click(screen.getByRole("button", { name: /transcode/i }));

    // The codec dropdown offers "Copy (no re-encode)".
    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const codecSelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "copy"),
    );
    expect(codecSelect).toBeDefined();
    fireEvent.change(codecSelect!, { target: { value: "copy" } });

    // FFmpeg cannot scale a stream it does not decode, so the size is
    // taken away rather than sent along with the request.
    const resolution = screen.getByLabelText(/resolution/i);
    expect(resolution).toBeDisabled();
  });
});
