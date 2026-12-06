/**
 * Tests for the "Terms & Legal" screen.
 *
 * The licence is part of the product rather than a page nobody reads, so
 * three things are pinned here: that the terms are actually shown, that
 * the acceptance is recorded, and that the acceptance carries the version
 * of the licence that was accepted.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { Legal, LICENCE_VERSION } from "@/features/legal/Legal";

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({
  api,
}));

const SETTINGS = {
  theme: "system",
  output_dir: "/tmp",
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
};

function installEngine(overrides: Record<string, unknown> = {}) {
  api.getSettings.mockResolvedValue({ settings: { ...SETTINGS, ...overrides } });
  api.updateSettings.mockImplementation(async (settings: Record<string, unknown>) => ({
    settings,
  }));
}

describe("the terms screen", () => {
  it("shows the terms themselves", async () => {
    installEngine();
    render(<Legal />);

    // The licence is shown clause by clause.
    await screen.findByText("1. Grant of licence");
    expect(screen.getByText("2. Educational and non-commercial use only")).toBeInTheDocument();
    expect(screen.getByText("3. You are responsible")).toBeInTheDocument();
    expect(screen.getByText("4. What you may not do")).toBeInTheDocument();
    expect(screen.getByText("11. Remedies and legal challenge")).toBeInTheDocument();
  });

  it("says that the use is educational only", async () => {
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    expect(
      screen.getAllByText(/educational, research, study, evaluation and/i).length,
    ).toBeGreaterThan(0);
  });

  it("says that decompiling, selling and modifying are not allowed", async () => {
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    expect(screen.getAllByText(/reverse engineer/i).length).toBeGreaterThan(0);
    expect(
      screen.getAllByText(/may not be decompiled, reverse engineered, modified, sold/i).length,
    ).toBeGreaterThan(0);
  });

  it("names the developer, and says that a breach is challenged legally", async () => {
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    expect(screen.getAllByText(/Sandeep Lohani/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/challenge it legally/i).length).toBeGreaterThan(0);
  });

  it("records the acceptance, with the version that was accepted", async () => {
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    fireEvent.click(screen.getByRole("button", { name: /accept these terms/i }));

    await waitFor(() => expect(api.updateSettings).toHaveBeenCalled());
    const saved = api.updateSettings.mock.calls[0][0];
    expect(saved.legal_terms_accepted).toBe(true);
    expect(saved.legal_terms_version).toBe(LICENCE_VERSION);
  });

  it("sends only the acceptance, and not the settings as a whole", async () => {
    // The engine presents conveniences of its own among the settings — the
    // folder the operating system keeps its downloads in, for one — and
    // those are not settings to change. Sending them back is refused by the
    // engine, so the acceptance would never be recorded.
    installEngine({ default_output_dir: "/home/test/Downloads" });
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    fireEvent.click(screen.getByRole("button", { name: /accept these terms/i }));

    await waitFor(() => expect(api.updateSettings).toHaveBeenCalled());
    const saved = api.updateSettings.mock.calls[0][0];
    expect(Object.keys(saved).sort()).toEqual(["legal_terms_accepted", "legal_terms_version"]);
  });

  it("acknowledges the terms again without an error", async () => {
    // The terms may be acknowledged again at any time — a button that
    // reports an error when it is pressed is worse than no button at all.
    installEngine({ legal_terms_accepted: true, legal_terms_version: "1.0" });
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    fireEvent.click(screen.getByRole("button", { name: /acknowledge again/i }));

    await waitFor(() => expect(api.updateSettings).toHaveBeenCalled());
    const saved = api.updateSettings.mock.calls[0][0];
    expect(saved.legal_terms_accepted).toBe(true);
    expect(saved.legal_terms_version).toBe(LICENCE_VERSION);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows that the terms were already accepted", async () => {
    installEngine({ legal_terms_accepted: true, legal_terms_version: "1.0" });
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    expect(await screen.findByText(/you accepted version/i)).toBeInTheDocument();
  });

  it("names the third-party components and their own licences", async () => {
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");
    expect(screen.getByText("Third-party components")).toBeInTheDocument();
    expect(screen.getAllByText(/yt-dlp/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/FFmpeg/).length).toBeGreaterThan(0);
  });

  it("says where to write, and the address is a link that opens a mail", async () => {
    // The licence asks the user to write in three places — for permission,
    // to exercise a right the law grants, and to send a contribution. An
    // address that is not given is an address that cannot be written to.
    installEngine();
    render(<Legal />);

    await screen.findByText("1. Grant of licence");

    expect(screen.getByText("Contact")).toBeInTheDocument();

    const links = screen.getAllByRole("link", { name: "osdev.admin@gmail.com" });
    expect(links.length).toBeGreaterThan(0);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "mailto:osdev.admin@gmail.com");
    }

    // The clauses that ask for a written request name the address too.
    expect(screen.getAllByText(/osdev\.admin@gmail\.com/).length).toBeGreaterThan(1);
  });
});
