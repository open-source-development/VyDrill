/**
 * Integration test for the Downloader screen against the real engine.
 *
 * Unlike the unit tests, this one starts the actual Python engine, mounts the
 * genuine bridge transport and reaches the actual network. The screen under
 * test performs the very same `fetch('/api/v1/<command>')` calls it performs
 * in the shipped application, so the test proves the screen's own code path —
 * paste, inspect, choose, enqueue — works against the engine the desktop app
 * ships, not against a mock.
 *
 * The live source is the one part of this test that cannot be controlled from
 * here. A shared CI runner has no residential IP address, and YouTube answers
 * such an address with a bot-confirmation challenge instead of the video's
 * metadata. That is a property of the machine the test runs on, not of the
 * screen under test, so the test reports it as *skipped* — carrying the
 * engine's own words as the reason — and keeps every real assertion for the
 * machines where the source does answer.
 */

import { afterAll, beforeAll, describe, expect, it, type TestContext } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mkdirSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import {
  EngineClient,
  isEnvironmentFailure,
  mountBridge,
  type BridgeHarness,
  type EngineError,
} from "@/test/engine";
import { Downloader } from "@/features/downloader/Downloader";

/** The URL used for the live test — YouTube's first video. */
const VIDEO_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw";
const VIDEO_TITLE = "Me at the zoo";

/** A job as the engine reports it. */
interface JobEntry {
  id: string;
  state: string;
  percent: number;
  error_code?: string | null;
  error_message?: string | null;
}

/**
 * The message the screen shows when it refuses to go on.
 *
 * The screen marks its error text with the `text-error` class, so the message
 * can be read wherever the screen puts it — beside the URL field after a
 * failed inspection, or in the alert after a failed enqueue.
 */
function screenError(): string | null {
  const text = Array.from(document.querySelectorAll(".text-error"))
    .map((node) => (node.textContent ?? "").trim())
    .filter(Boolean)
    .join(" | ");
  return text || null;
}

/** The error the bridge forwarded most recently. */
function lastBridgeError(bridge: BridgeHarness): EngineError | undefined {
  return bridge.errors[bridge.errors.length - 1];
}

/**
 * Inspect the live video and wait for the screen to reach a verdict.
 *
 * The screen either shows the real metadata or the engine's own rejection.
 * Waiting for whichever comes first means a rejected inspection reports what
 * the engine actually said instead of a bare timeout, and a rejection that
 * belongs to the machine is reported as skipped rather than as a failure.
 */
async function inspectTheVideo(
  ctx: TestContext,
  engine: EngineClient,
  bridge: BridgeHarness,
): Promise<void> {
  render(<Downloader />);

  const urlInput = await screen.findByLabelText("Source URL", undefined, { timeout: 30_000 });
  fireEvent.change(urlInput, { target: { value: VIDEO_URL } });
  fireEvent.click(screen.getByRole("button", { name: /inspect/i }));

  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    const rejection = screenError();
    if (rejection) {
      const failure = lastBridgeError(bridge);
      const code = failure?.code ?? "UNKNOWN";
      if (isEnvironmentFailure(code)) {
        ctx.skip(
          `the live source refused this runner: ${code} — ${failure?.message ?? rejection}`,
        );
      }
      throw new Error(`the engine rejected the inspection: ${rejection}\n${engine.logs()}`);
    }
    if (screen.queryAllByText(VIDEO_TITLE).length > 0) return;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`the inspection did not finish within 120s\n${engine.logs()}`);
}

/**
 * Wait for the screen to say that the download was queued.
 *
 * A refused enqueue is reported with the engine's own words, and a refusal
 * that belongs to the machine skips the test instead of failing it.
 */
async function waitForQueued(
  ctx: TestContext,
  engine: EngineClient,
  bridge: BridgeHarness,
): Promise<void> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (screen.queryAllByText(/added to the queue/i).length > 0) return;
    const rejection = screenError();
    if (rejection) {
      const failure = lastBridgeError(bridge);
      const code = failure?.code ?? "UNKNOWN";
      if (isEnvironmentFailure(code)) {
        ctx.skip(
          `the live source refused this runner: ${code} — ${failure?.message ?? rejection}`,
        );
      }
      throw new Error(`the engine rejected the enqueue: ${rejection}\n${engine.logs()}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`the download was not queued within 60s\n${engine.logs()}`);
}

/**
 * Wait for the engine to finish a job.
 *
 * `minimumCompleted` tells the two tests apart: the second one runs after the
 * first one's job has already finished, so it waits for a *second* completed
 * job rather than for the first.
 */
async function waitForCompletedJob(
  ctx: TestContext,
  engine: EngineClient,
  minimumCompleted: number,
): Promise<JobEntry> {
  const deadline = Date.now() + 240_000;
  while (Date.now() < deadline) {
    const listed = await engine.send<{ jobs: JobEntry[] }>("job.list", {});

    const broken = listed.jobs.find(
      (entry) => entry.state === "FAILED" || entry.state === "CANCELLED",
    );
    if (broken) {
      if (isEnvironmentFailure(broken.error_code)) {
        ctx.skip(
          `the live source refused this runner: ${broken.error_code} — ${broken.error_message ?? ""}`,
        );
      }
      throw new Error(
        `the job ended as ${broken.state}: ${broken.error_code ?? ""} ${broken.error_message ?? ""}\n${engine.logs()}`,
      );
    }

    const completed = listed.jobs.filter((entry) => entry.state === "COMPLETED");
    if (completed.length >= minimumCompleted) {
      return completed[completed.length - 1];
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  throw new Error(`the job did not finish within 240s\n${engine.logs()}`);
}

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

  it("inspects a YouTube URL, offers the real formats and downloads the result", async (ctx) => {
    // -- 1. Paste a URL and inspect it ------------------------------------
    await inspectTheVideo(ctx, engine, bridge);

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

    await waitForQueued(ctx, engine, bridge);

    // -- 5. The job runs to completion in the engine -----------------------
    const job = await waitForCompletedJob(ctx, engine, 1);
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

  it("gives a downloaded video the same enhanced audio as the stream", async (ctx) => {
    // -- 1. Paste a URL and inspect it ------------------------------------
    await inspectTheVideo(ctx, engine, bridge);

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

    await waitForQueued(ctx, engine, bridge);

    // -- 5. The job runs to completion in the engine -----------------------
    const job = await waitForCompletedJob(ctx, engine, 2);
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
