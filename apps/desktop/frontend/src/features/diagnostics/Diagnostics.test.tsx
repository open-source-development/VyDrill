/**
 * Tests for the update card on the Diagnostics screen.
 *
 * The updater is the one part of VyDrill that installs software, so the
 * tests are about what the screen says and about what the user is asked
 * to confirm — not about the installation itself, which is covered by the
 * engine's own tests.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { Diagnostics } from "@/features/diagnostics/Diagnostics";

const api = vi.hoisted(() => ({
  status: vi.fn(),
  capabilities: vi.fn(),
  updaterStatus: vi.fn(),
  updateComponent: vi.fn(),
  exportDiagnostics: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({
  api,
}));

const STATUS = {
  app_name: "VyDrill",
  tagline: "From Stream to Storage",
  version: "1.0.0",
  protocol_version: 1,
  platform: { system: "Linux", release: "6", os: "linux", arch: "x86_64", python: "3.12" },
  uptime_seconds: 12,
  binaries: {
    healthy: true,
    target: "linux-x86_64",
    binaries: [
      {
        name: "ffmpeg",
        found: true,
        path: "/usr/bin/ffmpeg",
        version: "ffmpeg version 6.1.1",
        source: "path",
        error: null,
      },
    ],
    provisioning: {
      static_ffmpeg_installed: true,
      static_ffmpeg_platform: "linux",
      can_fetch: true,
    },
  },
  capabilities: {
    available: true,
    error: null,
    configuration: "--enable-gpl",
    counts: { encoders: 1, decoders: 2, muxers: 3, demuxers: 4, filters: 5 },
  },
  javascript: {
    available: true,
    name: "deno",
    version: "2.0.0",
    path: "/usr/bin/deno",
    error: null,
    solver_available: true,
    solver_package: "yt-dlp-ejs",
    solver_version: "0.8.0",
    solver_error: null,
  },
  database: { healthy: true, schema_version: 3, path: "/data/vydrill.db" },
  sources: [],
  paths: {
    data_root: "/data",
    config_root: "/config",
    downloads: "/downloads",
    logs: "/logs",
    temp: "/tmp",
    portable: false,
  },
  queue: { counts: {} },
};

const UPDATER = {
  components: [
    {
      key: "yt-dlp",
      label: "yt-dlp (the extractor)",
      installed: "2026.10.26",
      latest: "2026.11.1",
      update_available: true,
      location: "/venv/site-packages/yt_dlp",
      detail: "The extractor reads the metadata.",
      can_update: true,
    },
    {
      key: "ffmpeg",
      label: "FFmpeg (the media tool)",
      installed: "8.0",
      latest: "8.0",
      update_available: false,
      location: "/venv/bin/ffmpeg",
      detail: "FFmpeg does the joining.",
      can_update: true,
    },
  ],
  python: "/venv/bin/python",
  environment: "/venv/bin",
  can_update: true,
};

function installEngine() {
  api.status.mockResolvedValue(STATUS);
  api.capabilities.mockResolvedValue({ capabilities: STATUS.capabilities });
  api.updaterStatus.mockResolvedValue(UPDATER);
  api.updateComponent.mockResolvedValue({
    ok: true,
    component: "yt-dlp",
    updated: true,
    before: "2026.10.26",
    after: "2026.11.1",
    message: "yt-dlp was updated from 2026.10.26 to 2026.11.1.",
  });
}

describe("the diagnostics screen", () => {
  it("shows the tools that can be updated", async () => {
    installEngine();
    render(<Diagnostics />);

    expect(await screen.findByText("yt-dlp (the extractor)")).toBeInTheDocument();
    expect(screen.getByText("FFmpeg (the media tool)")).toBeInTheDocument();
  });

  it("says which version is installed, and whether a newer one exists", async () => {
    installEngine();
    render(<Diagnostics />);

    await screen.findByText("yt-dlp (the extractor)");
    expect(screen.getByText("update available")).toBeInTheDocument();
    expect(screen.getByText("up to date")).toBeInTheDocument();
    expect(screen.getByText("2026.10.26")).toBeInTheDocument();
  });

  it("says that the update only touches VyDrill's own environment", async () => {
    installEngine();
    render(<Diagnostics />);

    await screen.findByText("yt-dlp (the extractor)");
    expect(
      screen.getByText(/separate downloader of your own is left exactly as it was/i),
    ).toBeInTheDocument();
  });

  it("updates the tool the user asks for", async () => {
    installEngine();
    render(<Diagnostics />);

    await screen.findByText("yt-dlp (the extractor)");
    const buttons = screen.getAllByRole("button", { name: /update/i });
    fireEvent.click(buttons[0]);

    await waitFor(() => expect(api.updateComponent).toHaveBeenCalledWith("yt-dlp"));
    expect(await screen.findByText(/yt-dlp was updated from/i)).toBeInTheDocument();
  });

  it("reports a failure rather than claiming a success", async () => {
    installEngine();
    api.updateComponent.mockRejectedValue(new Error("The update of yt-dlp failed."));
    render(<Diagnostics />);

    await screen.findByText("yt-dlp (the extractor)");
    const buttons = screen.getAllByRole("button", { name: /update/i });
    fireEvent.click(buttons[0]);

    expect(await screen.findByText(/The update of yt-dlp failed\./)).toBeInTheDocument();
  });

  it("says where to write when something is not working", async () => {
    // The support bundle is what the user attaches to the mail, so the
    // address belongs right beside it.
    installEngine();
    render(<Diagnostics />);

    await screen.findByText("yt-dlp (the extractor)");

    const link = screen.getByRole("link", { name: "osdev.admin@gmail.com" });
    expect(link).toHaveAttribute("href", "mailto:osdev.admin@gmail.com");
    expect(screen.getByText(/Attach the bundle and write to/i)).toBeInTheDocument();
  });
});
