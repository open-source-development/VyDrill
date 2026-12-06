/**
 * Tests for the application's shell: the author's signature and the promise
 * that a delete never throws the user's media away.
 *
 * The signature is the one piece of the interface that is always on screen,
 * so it has to be legible in both themes — which means a real colour, not a
 * muted grey.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { App, AUTHOR_SIGNATURE } from "@/app/App";
import { ThemeProvider } from "@/themes/ThemeProvider";
import { LibraryScreen } from "@/features/library/Library";

/** The path of the file the library entry points at. */
const MEDIA_PATH = "/home/user/Videos/Kept Video.mp4";

const api = vi.hoisted(() => ({
  status: vi.fn(async () => null),
  listJobs: vi.fn(async () => ({ jobs: [], total: 0 })),
  searchLibrary: vi.fn(),
  deleteLibraryEntry: vi.fn(),
  removeFromLibrary: vi.fn(),
  reveal: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}));

const ipc = vi.hoisted(() => ({
  subscribe: vi.fn(() => () => {}),
}));

vi.mock("@/services/ipc", () => ({ api, ipc }));

vi.mock("@/features/stream/Stream", () => ({
  Stream: ({
    onBackgroundPlaybackChange,
    onPictureInPictureChange,
  }: {
    onBackgroundPlaybackChange?: (enabled: boolean) => void;
    onPictureInPictureChange?: (active: boolean) => void;
  }) => (
    <div data-testid="stream-player">
      <button
        type="button"
        onClick={() => onBackgroundPlaybackChange?.(true)}
      >
        Keep playback
      </button>
      <button
        type="button"
        onClick={() => onPictureInPictureChange?.(true)}
      >
        Enter Picture-in-Picture
      </button>
    </div>
  ),
}));

/** Render the shell the way the application does. */
function renderApp() {
  return render(
    <ThemeProvider>
      <App />
    </ThemeProvider>,
  );
}

describe("the author's signature", () => {
  it("is shown on every screen", async () => {
    renderApp();

    const signature = await screen.findByText(AUTHOR_SIGNATURE);

    expect(signature).toBeInTheDocument();
    expect(signature).toHaveTextContent("CodedBy:SandeepLohani");
  });

  it("does not repeat the contact address beside it", async () => {
    renderApp();

    await screen.findByText(AUTHOR_SIGNATURE);

    // Support remains available from Diagnostics and Terms & Legal. The
    // ordinary screen footer carries only the compact signature.
    expect(screen.queryByRole("link", { name: "osdev.admin@gmail.com" })).not.toBeInTheDocument();
    expect(screen.queryByText("osdev.admin@gmail.com")).not.toBeInTheDocument();
  });

  it("is bold and carries its own colour", async () => {
    renderApp();

    const signature = await screen.findByText(AUTHOR_SIGNATURE);

    // The weight has to be there: a muted grey at ten pixels was easy to miss.
    expect(signature.className).toContain("font-bold");

    // The colour is a dedicated token, so it can be legible in both themes
    // instead of inheriting the muted foreground colour.
    expect(signature.className).toContain("text-signature");
    expect(signature.className).toContain("bg-signature-soft");
  });
});

describe("the navigation", () => {
  it("does not put a global output-folder button in the header", async () => {
    renderApp();

    await screen.findByText(AUTHOR_SIGNATURE);

    expect(screen.queryByRole("button", { name: /open output folder/i })).not.toBeInTheDocument();
  });

  it("uses a compact rail at small window sizes", async () => {
    renderApp();

    const navigation = await screen.findByRole("navigation");
    expect(navigation.parentElement).toHaveClass("w-[72px]", "lg:w-60");

    const scroller = await screen.findByTestId("screen-scroll");
    expect(scroller).toHaveClass("overscroll-contain");
  });

  it("uses a full-width bottom navigation bar on a phone", async () => {
    const media = vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({
      matches: query.includes("max-width: 767px"),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }));

    try {
      renderApp();
      await screen.findByText(AUTHOR_SIGNATURE);

      const navigation = screen.getByRole("navigation", {
        name: "Application navigation",
      });
      expect(navigation).toHaveClass("grid", "grid-cols-5");
      expect(navigation).not.toHaveClass("overflow-x-auto");
      expect(navigation.parentElement?.parentElement).toHaveClass("flex-col");

      // The narrow desktop sidebar is not rendered on a phone.
      expect(screen.getAllByRole("navigation")).toHaveLength(1);

      // The brand has a fixed place in the compact header.  The title is
      // allowed to shrink, but the two can never be laid over one another.
      const brand = screen.getByAltText("VyDrill");
      const heading = screen.getByRole("heading", { name: "Dashboard" });
      expect(brand).toHaveClass("h-7", "w-12", "shrink-0");
      expect(brand.parentElement).toHaveClass("gap-3");
      expect(heading.parentElement?.parentElement).toBe(brand.parentElement);

      // The less common screens live behind More instead of being squeezed
      // into a horizontal strip that the user has to discover by scrolling.
      const more = screen.getByRole("button", { name: "More screens" });
      fireEvent.click(more);
      expect(screen.getByRole("group", { name: "More screens" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "History" }));
      expect(screen.getByRole("heading", { name: "History" })).toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "More screens" })).not.toBeInTheDocument();
    } finally {
      media.mockRestore();
    }
  });

  it("keeps the dashboard bounded while other screens may scroll", async () => {
    renderApp();

    const scroller = await screen.findByTestId("screen-scroll");
    expect(scroller).toHaveClass("overflow-hidden");

    scroller.scrollTop = 120;
    fireEvent.click(screen.getByRole("button", { name: /^stream$/i }));

    await waitFor(() => expect(scroller).toHaveClass("overflow-y-auto"));
    expect(scroller.scrollTop).toBe(0);
  });

  it("keeps the stream mounted when background playback is active", async () => {
    renderApp();

    fireEvent.click(await screen.findByRole("button", { name: /^stream$/i }));
    fireEvent.click(screen.getByRole("button", { name: /keep playback/i }));
    const player = screen.getByTestId("stream-player");
    fireEvent.click(screen.getByRole("button", { name: /^downloader$/i }));

    // The player is out of sight, but it has not been torn down: the very
    // same media element and engine session are still alive behind it.
    expect(screen.getByTestId("stream-player")).toBe(player);
    // The mode is controlled only from the Player card. It is not repeated
    // as global text on Dashboard or any other screen.
    expect(screen.queryByText("Background playback")).not.toBeInTheDocument();
  });

  it("keeps the stream mounted while Picture-in-Picture is active", async () => {
    renderApp();

    fireEvent.click(await screen.findByRole("button", { name: /^stream$/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /enter picture-in-picture/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: /^downloader$/i }));

    expect(screen.getByTestId("stream-player")).toBeInTheDocument();
    expect(screen.getByText("Picture-in-Picture")).toBeInTheDocument();
  });

  it("keeps the same stream mounted and returns to it without a blank page", async () => {
    renderApp();

    fireEvent.click(await screen.findByRole("button", { name: /^stream$/i }));
    const player = screen.getByTestId("stream-player");
    fireEvent.click(screen.getByRole("button", { name: /^downloader$/i }));

    // Navigation hides the Stream component; it does not destroy it. The
    // same media element and engine session are still there in the
    // background, so returning cannot show a fresh, empty Stream screen.
    expect(screen.getByTestId("stream-player")).toBe(player);

    fireEvent.click(screen.getByRole("button", { name: /^stream$/i }));
    expect(screen.getByTestId("stream-player")).toBe(player);
  });

  it("offers the terms and the legal screen", async () => {
    renderApp();

    const entry = await screen.findByRole("button", { name: /terms & legal/i });
    expect(entry).toBeInTheDocument();
  });

  it("takes the user to the terms when they are picked", async () => {
    api.getSettings.mockResolvedValue({
      settings: {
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
      },
    });

    renderApp();

    fireEvent.click(await screen.findByRole("button", { name: /terms & legal/i }));

    expect(await screen.findByText("1. Grant of licence")).toBeInTheDocument();
  });
});

describe("deleting a library entry", () => {
  it("keeps the downloaded file on the disk", async () => {
    api.searchLibrary.mockResolvedValue({
      items: [
        {
          id: "lib-1",
          title: "Kept Video",
          path: MEDIA_PATH,
          size_bytes: 1024,
          container: "mp4",
          video_codec: "h264",
          audio_codec: "aac",
          verified_at: 0,
          missing: false,
          tags: [],
          last_seen_at: 0,
        },
      ],
    });
    api.deleteLibraryEntry.mockResolvedValue({
      ok: true,
      deleted: false,
      path: MEDIA_PATH,
      error: null,
    });

    render(<LibraryScreen />);

    const entry = await screen.findByText("Kept Video");
    expect(entry).toBeInTheDocument();

    // The confirmation has to say that the file is kept.
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: /^delete$/i }));

    await waitFor(() => expect(api.deleteLibraryEntry).toHaveBeenCalledWith("lib-1"));
    expect(confirm.mock.calls[0][0]).toMatch(/kept on the disk/i);

    // The entry goes away from VyDrill — and the message says so.
    await waitFor(() =>
      expect(screen.getByText(/the file was kept on the disk/i)).toBeInTheDocument(),
    );
  });

  it("never asks the engine to remove the file", async () => {
    api.searchLibrary.mockResolvedValue({ items: [] });
    api.deleteLibraryEntry.mockResolvedValue({
      ok: true,
      deleted: false,
      path: MEDIA_PATH,
      error: null,
    });

    render(<LibraryScreen />);

    await waitFor(() => expect(api.searchLibrary).toHaveBeenCalled());

    // The old command deleted the file from the disk. It is gone: the only
    // way to delete a library entry is the one that keeps the media.
    expect(api.deleteLibraryEntry).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /delete file/i })).not.toBeInTheDocument();
  });
});
