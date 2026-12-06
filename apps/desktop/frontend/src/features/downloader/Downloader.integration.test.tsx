/**
 * Integration test for the Downloader screen against the real engine.
 *
 * Unlike the unit tests, this one starts the actual Python engine, mounts the
 * genuine bridge transport and reaches the actual network. The screen under
 * test performs the very same `fetch('/api/v1/<command>')` calls it performs
 * in the shipped application, so the test proves the screen's own code path —
 * paste, inspect, choose, enqueue — works against the engine the desktop app
 * ships, not against a mock.
 */

import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mkdirSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import { EngineClient, mountBridge, type BridgeHarness } from "@/test/engine";
import { Downloader } from "@/features/downloader/Downloader";

/** The URL used for the live test — YouTube's first video. */
const VIDEO_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw";
const VIDEO_TITLE = "Me at the zoo";

describe("Downloader screen against the real engine", () => {
  let engine: EngineClient;
  let bridge: BridgeHarness;

  beforeAll(async () => {
    engine = new EngineClient();
    await engine.waitUntilReady();
    // Mount the bridge transport so the interface talks to the live engine.
    bridge = mountBridge(engine);
  }, 120_000);

  afterAll(async () => {
    bridge?.restore();
    await engine?.stop();
  });

  it("inspects a YouTube URL, offers the real formats and downloads the result", async () => {
    render(<Downloader />);

    // -- 1. Paste a URL and inspect it ------------------------------------
    const urlInput = await screen.findByLabelText("Source URL", undefined, { timeout: 30_000 });
    fireEvent.change(urlInput, { target: { value: VIDEO_URL } });

    const inspectButton = screen.getByRole("button", { name: /inspect/i });
    fireEvent.click(inspectButton);

    // The real metadata arrives from YouTube through the engine.
    await screen.findByText(VIDEO_TITLE, undefined, { timeout: 120_000 });

    expect(screen.getByText("Quality and format")).toBeInTheDocument();
    // The screen reports how many streams the source really offered.
    expect(screen.getAllByText(/\d+ available/i).length).toBeGreaterThan(0);

    // -- 2. Only formats the source really offers are listed --------------
    const formatButtons = screen
      .getAllByRole("button")
      .filter((button) => button.getAttribute("aria-pressed") !== null);
    expect(formatButtons.length).toBeGreaterThan(0);

    // The container list comes from the installed FFmpeg's muxers. Several
    // select elements share the screen, so the container list is identified by
    // the containers it offers.
    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const containerSelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "mp4"),
    );
    expect(containerSelect).toBeDefined();
    const containers = Array.from(containerSelect!.options).map((option) => option.value);
    expect(containers).toContain("mp4");
    expect(containers.length).toBeGreaterThan(1);

    // -- 3. Point the output at a scratch folder ---------------------------
    const outputInput = screen.getByPlaceholderText("/path/to/downloads");
    const outputDir = join(engine.root, "downloads");
    mkdirSync(outputDir, { recursive: true });
    fireEvent.change(outputInput, { target: { value: outputDir } });

    // -- 4. Enqueue --------------------------------------------------------
    const enqueueButton = screen.getByRole("button", { name: /add to queue/i });
    await waitFor(() => expect(enqueueButton).not.toBeDisabled());
    fireEvent.click(enqueueButton);

    await waitFor(
      () => {
        // Surface the engine's own rejection rather than a generic timeout.
        const failures = Array.from(document.querySelectorAll(".text-error"))
          .map((node) => node.textContent ?? "")
          .filter(Boolean);
        if (failures.length > 0) {
          throw new Error(
            `the engine rejected the job: ${failures.join(" | ")}\n${engine.logs()}`,
          );
        }
        expect(screen.getByText(/added to the queue/i)).toBeInTheDocument();
      },
      { timeout: 60_000 },
    );

    // -- 5. The job runs to completion in the engine -----------------------
    const job = await waitFor(
      async () => {
        const listed = await engine.send<{
          jobs: Array<{
            id: string;
            state: string;
            percent: number;
            error_code?: string | null;
            error_message?: string | null;
          }>;
        }>("job.list", {});

        const created = listed.jobs.find((entry) => entry.state === "COMPLETED");
        if (!created) {
          const summary = listed.jobs
            .map((entry) => `${entry.state} ${entry.percent}% ${entry.error_code ?? ""} ${entry.error_message ?? ""}`)
            .join(" | ");
          const broken = listed.jobs.find(
            (entry) => entry.state === "FAILED" || entry.state === "CANCELLED",
          );
          if (broken) {
            throw new Error(
              `the job ended as ${broken.state}: ${broken.error_code ?? ""} ${broken.error_message ?? ""}\n${engine.logs()}`,
            );
          }
          throw new Error(`the job has not completed yet — ${summary || "no jobs"}\n${engine.logs()}`);
        }
        return created;
      },
      { timeout: 240_000, interval: 1_000 },
    );
    expect(job.state).toBe("COMPLETED");

    // -- 6. A real media file was produced ---------------------------------
    const files = readdirSync(outputDir).filter((name) => !name.endsWith(".part"));
    expect(files.length).toBeGreaterThan(0);

    const produced = files.map((name) => join(outputDir, name));
    for (const file of produced) {
      expect(statSync(file).size).toBeGreaterThan(0);
    }

    // -- 7. And the engine agrees the file is valid ------------------------
    const probed = await engine.send<{
      probe: {
        format_name?: string;
        size_bytes?: number;
        video_streams: Array<{ width?: number; height?: number }>;
        audio_streams: unknown[];
      };
    }>("media.probe", { path: produced[0] });

    expect(probed.probe.format_name).toContain("mp4");
    expect(probed.probe.size_bytes).toBeGreaterThan(0);
    // A merged download has both a picture and a soundtrack.
    expect(probed.probe.video_streams.length).toBeGreaterThan(0);
    expect(probed.probe.audio_streams.length).toBeGreaterThan(0);
  }, 420_000);

  it("gives a downloaded video the same enhanced audio as the stream", async () => {
    render(<Downloader />);

    // -- 1. Paste a URL and inspect it ------------------------------------
    const urlInput = await screen.findByLabelText("Source URL", undefined, { timeout: 30_000 });
    fireEvent.change(urlInput, { target: { value: VIDEO_URL } });
    fireEvent.click(screen.getByRole("button", { name: /inspect/i }));
    await screen.findByText(VIDEO_TITLE, undefined, { timeout: 120_000 });

    // -- 2. Point the output at a scratch folder ---------------------------
    const outputInput = screen.getByPlaceholderText("/path/to/downloads");
    const outputDir = join(engine.root, "enhanced-downloads");
    mkdirSync(outputDir, { recursive: true });
    fireEvent.change(outputInput, { target: { value: outputDir } });

    // -- 3. Ask for 320 kbps and for the loudness to be levelled -----------
    // The source's own audio is Opus; the improved sound is AAC, exactly as
    // the live stream's is.
    const selects = screen.getAllByRole("combobox") as HTMLSelectElement[];
    const qualitySelect = selects.find((select) =>
      Array.from(select.options).some((option) => option.value === "320"),
    );
    expect(qualitySelect).toBeDefined();
    fireEvent.change(qualitySelect!, { target: { value: "320" } });

    fireEvent.click(screen.getByLabelText(/Enhance the audio/));

    // The screen says what it will do — the sound is re-encoded, the
    // picture is copied over.
    expect(screen.getByText(/levelled to -14 LUFS and carried at 320 kbps/i)).toBeInTheDocument();

    // -- 4. Enqueue --------------------------------------------------------
    const enqueueButton = screen.getByRole("button", { name: /add to queue/i });
    await waitFor(() => expect(enqueueButton).not.toBeDisabled());
    fireEvent.click(enqueueButton);

    await waitFor(
      () => expect(screen.getByText(/added to the queue/i)).toBeInTheDocument(),
      { timeout: 60_000 },
    );

    // -- 5. The job runs to completion in the engine -----------------------
    const job = await waitFor(
      async () => {
        const listed = await engine.send<{
          jobs: Array<{
            id: string;
            state: string;
            error_code?: string | null;
            error_message?: string | null;
          }>;
        }>("job.list", {});

        const completed = listed.jobs.filter((entry) => entry.state === "COMPLETED");
        const broken = listed.jobs.find(
          (entry) => entry.state === "FAILED" || entry.state === "CANCELLED",
        );
        if (broken) {
          throw new Error(
            `the job ended as ${broken.state}: ${broken.error_code ?? ""} ${broken.error_message ?? ""}\n${engine.logs()}`,
          );
        }
        // The first test's job is also in the list; wait for a second one.
        if (completed.length < 2) {
          throw new Error("the enhanced job has not completed yet");
        }
        return completed[completed.length - 1];
      },
      { timeout: 240_000, interval: 1_000 },
    );
    expect(job.state).toBe("COMPLETED");

    // -- 6. The file kept the name it was given ---------------------------
    const files = readdirSync(outputDir).filter((name) => !name.endsWith(".part"));
    expect(files).toContain(`${VIDEO_TITLE}.mp4`);
    // No working file is left behind.
    expect(files.filter((name) => name.includes("vydrill-improving"))).toHaveLength(0);
    expect(files.filter((name) => name.includes("converted"))).toHaveLength(0);

    // -- 7. The sound was improved, the picture was not --------------------
    const probed = await engine.send<{
      probe: {
        video_streams: Array<{ codec_name?: string }>;
        audio_streams: Array<{ codec_name?: string; bit_rate?: number }>;
      };
    }>("media.probe", { path: join(outputDir, `${VIDEO_TITLE}.mp4`) });

    expect(probed.probe.video_streams.length).toBeGreaterThan(0);
    expect(probed.probe.audio_streams.length).toBeGreaterThan(0);
    // The source carries Opus; the improved sound is AAC, as the stream's is.
    expect(probed.probe.audio_streams[0].codec_name).toBe("aac");
  }, 420_000);
});
