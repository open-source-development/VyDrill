/**
 * Tests for the player.
 *
 * The player owns the timeline, so three things have to hold:
 *
 * * the playback speed can be chosen, and the choice reaches the media;
 * * a seek is carried out the way the delivery mode asks for — inside the
 *   media when it is complete, and through the screen when the media is
 *   still being written;
 * * the playlist buttons move to the neighbouring item.
 *
 * Two more things belong to the player as well:
 *
 * * a live stream is fed through a media source, because a stream without
 *   a length can only be played at one speed;
 * * the media that follows another one is started without the user asking
 *   for it, so that the player moves on by itself.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";

import { Player, type PlayerHandle } from "@/features/stream/Player";

const api = vi.hoisted(() => ({
  setNativeFullscreen: vi.fn(),
  nativePictureInPictureStatus: vi.fn(),
  setNativePictureInPicture: vi.fn(),
  setNativeMediaState: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({ api }));

beforeEach(() => {
  api.setNativeFullscreen.mockReset();
  api.nativePictureInPictureStatus.mockReset();
  api.setNativePictureInPicture.mockReset();
  api.setNativeMediaState.mockReset();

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
});

/** Open the speed menu and pick one of the speeds. */
function chooseSpeed(rate: number) {
  fireEvent.click(screen.getByRole("button", { name: "Playback speed" }));
  fireEvent.click(screen.getByRole("option", { name: `${rate}×` }));
}

describe("the player", () => {
  it("offers the playback speeds the user asked for", () => {
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Playback speed" }));

    const options = screen.getAllByRole("option").map((option) => option.textContent);
    expect(options).toContain("0.5×");
    expect(options).toContain("1×");
    expect(options).toContain("1.25×");
    expect(options).toContain("1.5×");
    expect(options).toContain("1.75×");
    expect(options).toContain("2×");
    expect(options).toContain("4×");
    expect(options).toContain("10×");
  });

  it("reports the speed the user chose", () => {
    const onRateChange = vi.fn();
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={onRateChange}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    chooseSpeed(1.25);

    expect(onRateChange).toHaveBeenCalledWith(1.25);
  });

  it("pauses on another screen when background playback is off", () => {
    const { container, rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        active
        backgroundPlayback={false}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        active={false}
        backgroundPlayback={false}
      />,
    );

    expect(pause).toHaveBeenCalledTimes(1);
  });

  it("does not start newly loaded media on a hidden screen when background playback is off", () => {
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        active={false}
        backgroundPlayback={false}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    const play = vi.spyOn(video, "play").mockResolvedValue(undefined);
    fireEvent.loadedMetadata(video);

    expect(play).not.toHaveBeenCalled();
  });

  it("keeps playing on another screen when background playback is on", () => {
    const { container, rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        active
        backgroundPlayback={false}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        active={false}
        backgroundPlayback
      />,
    );

    expect(pause).not.toHaveBeenCalled();
  });

  it("puts the chosen speed on the media", () => {
    const { container, rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video.playbackRate).toBe(1);

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1.5}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    expect(video.playbackRate).toBe(1.5);
    // The next media pipeline starts at the default speed, so it has to
    // carry the chosen one as well.
    expect(video.defaultPlaybackRate).toBe(1.5);
  });

  it("leaves the pitch of the music alone when it is not told what to do", () => {
    const { container, rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement & {
      preservesPitch?: boolean;
    };
    // The music studio's key lock sets the setting on the element itself.
    video.preservesPitch = true;

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1.5}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    expect(video.playbackRate).toBe(1.5);
    expect(video.preservesPitch).toBe(true);
  });

  it("keeps the pitch of the music when the key lock is on", () => {
    const { container, rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        preservePitch
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement & {
      preservesPitch?: boolean;
    };
    expect(video.preservesPitch).toBe(true);

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={2}
        onRateChange={() => undefined}
        preservePitch
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    expect(video.playbackRate).toBe(2);
    expect(video.preservesPitch).toBe(true);
  });

  it("keeps the speed when the media pipeline is rebuilt", () => {
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1.75}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;

    // The web view resets the running pipeline to the default speed when it
    // rebuilds it — which happens whenever the buffer runs dry.
    video.playbackRate = 1;
    fireEvent.canPlay(video);
    expect(video.playbackRate).toBe(1.75);
  });

  it("seeks inside the media when it is complete", async () => {
    const onSeek = vi.fn();

    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={onSeek}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    const slider = screen.getByLabelText("Seek");
    fireEvent.change(slider, { target: { value: "300" } });
    fireEvent.keyUp(slider, { key: "Enter" });

    // The media is complete, so the player moves inside it itself.
    await waitFor(() => expect(video.currentTime).toBe(300));
    expect(onSeek).not.toHaveBeenCalled();
  });

  it("hands the seek to the screen when the media is still arriving", async () => {
    const onSeek = vi.fn();
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        onSeek={onSeek}
      />,
    );

    const slider = screen.getByLabelText("Seek");
    fireEvent.change(slider, { target: { value: "300" } });
    fireEvent.keyUp(slider, { key: "Enter" });

    await waitFor(() => expect(onSeek).toHaveBeenCalledWith(300), { timeout: 2000 });
  });

  it("moves inside the part that has already arrived", async () => {
    const onSeek = vi.fn();
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        onSeek={onSeek}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    // The first five minutes have arrived; the rest is still on its way.
    Object.defineProperty(video, "buffered", {
      configurable: true,
      value: { length: 1, start: () => 0, end: () => 300 },
    });
    fireEvent.progress(video);

    const slider = screen.getByLabelText("Seek");
    fireEvent.change(slider, { target: { value: "120" } });
    fireEvent.keyUp(slider, { key: "Enter" });

    // The bytes are in the file, so the player moves inside it itself.
    await waitFor(() => expect(video.currentTime).toBe(120));
    expect(onSeek).not.toHaveBeenCalled();
  });

  it("seeks once when the slider is released", async () => {
    const onSeek = vi.fn();
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        onSeek={onSeek}
      />,
    );

    const slider = screen.getByLabelText("Seek");
    fireEvent.change(slider, { target: { value: "300" } });
    fireEvent.pointerUp(slider);

    await waitFor(() => expect(onSeek).toHaveBeenCalledTimes(1), { timeout: 2000 });
    expect(onSeek).toHaveBeenCalledWith(300);

    // The debounce timer that would have carried the seek out a second
    // time is gone, so nothing else happens afterwards.
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(onSeek).toHaveBeenCalledTimes(1);
  });

  it("keeps the position the user chose while the new stream is opened", async () => {
    const onSeek = vi.fn();
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        onSeek={onSeek}
      />,
    );

    const slider = screen.getByLabelText("Seek");
    fireEvent.change(slider, { target: { value: "300" } });
    fireEvent.pointerUp(slider);

    await waitFor(() => expect(onSeek).toHaveBeenCalledWith(300), { timeout: 2000 });

    // The old media is still playing at its own place; the player shows the
    // place the user asked for instead of snapping back.
    await waitFor(() => expect(slider).toHaveValue("300"));
  });

  it("draws the volume level as a filled line", () => {
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const volume = screen.getByLabelText("Volume") as HTMLInputElement;
    const track = volume.parentElement?.querySelector("div");
    const fill = track?.querySelector("div") as HTMLElement | null;

    // The level is a line that is filled, not only a thumb.
    expect(fill).not.toBeNull();
    expect(fill?.style.width).toBe("100%");
    expect(fill?.className).toContain("transition-[width]");

    fireEvent.change(volume, { target: { value: "0.5" } });
    expect(fill?.style.width).toBe("50%");
  });

  it("offers the playlist buttons only when there is a playlist", () => {
    const { rerender } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    expect(screen.queryByRole("button", { name: "Next video" })).not.toBeInTheDocument();

    rerender(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        onNext={() => undefined}
        onPrevious={() => undefined}
        hasNext
        hasPrevious
      />,
    );

    expect(screen.getByRole("button", { name: "Next video" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous video" })).toBeInTheDocument();
  });

  it("disables the playlist buttons at the ends of the playlist", () => {
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        onNext={() => undefined}
        hasNext={false}
      />,
    );

    expect(screen.getByRole("button", { name: "Next video" })).toBeDisabled();
  });

  it("draws the title of the video over the picture", () => {
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        title="Big Buck Bunny"
        subtitle="Blender Foundation"
      />,
    );

    // The title says what is playing without the user having to look away
    // from the picture — the way the source's own player does it.
    expect(screen.getByText("Big Buck Bunny")).toBeInTheDocument();
    expect(screen.getByText("Blender Foundation")).toBeInTheDocument();
  });

  it("draws no title when there is none", () => {
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    expect(screen.queryByText("Big Buck Bunny")).not.toBeInTheDocument();
  });

  it("keeps the controls on the screen outside fullscreen", () => {
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const controls = container.querySelector(
      '[aria-label="Seek"]',
    )?.parentElement?.parentElement as HTMLElement;
    expect(controls.className).not.toContain("opacity-0");
  });

  it("hides the controls in fullscreen while playing and brings them back on a tap", async () => {
    // The controls retire only in the immersive layout, which on the phone
    // is reached through the native shell — so this test plays the part of
    // an Android WebView.
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    vi.useFakeTimers();
    try {
      api.setNativeFullscreen.mockResolvedValue({
        ok: true,
        supported: true,
        active: true,
      });
      const { container } = render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
        />,
      );

      fireEvent.click(
        screen.getByRole("button", { name: "Full screen" }),
      );
      await act(async () => {
        await vi.runAllTimersAsync();
      });

      const video = container.querySelector("video") as HTMLVideoElement;
      Object.defineProperty(video, "paused", { configurable: true, value: false });
      act(() => {
        fireEvent.play(video);
      });

      const controls = container.querySelector(
        '[aria-label="Seek"]',
      )?.parentElement?.parentElement as HTMLElement;
      expect(controls.className).toContain("flex-none shrink-0");

      // While the fullscreen video plays, the controls step aside.
      act(() => {
        vi.advanceTimersByTime(4000);
      });
      expect(controls.className).toContain("opacity-0");

      // A tap on the picture brings them back instead of pausing.
      act(() => {
        fireEvent.click(video);
      });
      expect(controls.className).not.toContain("opacity-0");
      expect(controls.className).not.toContain("pointer-events-none");
      expect(video.paused).toBe(false);
    } finally {
      userAgent.mockRestore();
      api.setNativeFullscreen.mockReset();
      vi.useRealTimers();
    }
  });

  it("takes the title away by itself while the video plays, and brings it back", async () => {
    vi.useFakeTimers();
    try {
      const { container } = render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          title="Big Buck Bunny"
        />,
      );

      const video = container.querySelector("video") as HTMLVideoElement;
      // The video is playing, so the title fades away by itself.
      Object.defineProperty(video, "paused", { configurable: true, value: false });
      fireEvent.play(video);

      const title = screen.getByText("Big Buck Bunny");
      expect(title.parentElement?.className).toContain("opacity-100");

      act(() => {
        vi.advanceTimersByTime(4000);
      });
      expect(title.parentElement?.className).toContain("opacity-0");

      // The mouse moves: the title comes back.
      fireEvent.mouseMove(container.firstElementChild as Element);
      expect(title.parentElement?.className).toContain("opacity-100");
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the title on the screen while the video is paused", async () => {
    vi.useFakeTimers();
    try {
      const { container } = render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          title="Big Buck Bunny"
        />,
      );

      const video = container.querySelector("video") as HTMLVideoElement;
      Object.defineProperty(video, "paused", { configurable: true, value: false });
      fireEvent.play(video);
      act(() => {
        vi.advanceTimersByTime(4000);
      });

      // The user pauses the video: they are looking at it, so the title
      // stays where it is.
      Object.defineProperty(video, "paused", { configurable: true, value: true });
      fireEvent.pause(video);

      const title = screen.getByText("Big Buck Bunny");
      expect(title.parentElement?.className).toContain("opacity-100");
    } finally {
      vi.useRealTimers();
    }
  });
});

  it("shows that music-only playback carries no picture", () => {
    render(
      <Player
        src="/api/v1/stream/music"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        audioOnly
      />,
    );

    expect(screen.getByText("Music only")).toBeInTheDocument();
    expect(
      screen.getByText("No video data is being downloaded"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Full screen" }),
    ).not.toBeInTheDocument();
  });

describe("Android fullscreen", () => {
  it("uses the native shell and follows the state Android reports", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    api.setNativeFullscreen.mockResolvedValue({
      ok: true,
      supported: true,
      active: true,
    });

    try {
      render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "Full screen" }));

      await waitFor(() =>
        expect(api.setNativeFullscreen).toHaveBeenCalledWith(true),
      );
      // The shell answers before the interface has drawn the answer, so
      // the button is looked for with a little patience.
      await waitFor(() =>
        expect(
          screen.getByRole("button", { name: "Leave full screen" }),
        ).toBeInTheDocument(),
      );

      await waitFor(() =>
        expect(document.querySelector("[data-native-fullscreen]")).not.toBeNull(),
      );
      const fullscreenContainer = document.querySelector(
        "[data-native-fullscreen]",
      ) as HTMLElement;
      expect(fullscreenContainer.className).toContain("flex-col");
      const fullscreenVideo = fullscreenContainer.querySelector("video");
      expect(fullscreenVideo?.className).toContain("h-full");
      expect(fullscreenVideo?.className).toContain("object-contain");

      // Android's Back button ends native fullscreen and reports that real
      // state back to the interface.
      fireEvent(
        window,
        new CustomEvent("vydrill:native-fullscreen", {
          detail: { active: false },
        }),
      );

      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Full screen" })).toBeInTheDocument(),
      );
    } finally {
      userAgent.mockRestore();
      api.setNativeFullscreen.mockReset();
    }
  });

  it("keeps the seek slider, volume, speed and fullscreen controls visible after rotation", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    api.setNativeFullscreen.mockResolvedValue({
      ok: true,
      supported: true,
      active: true,
    });

    try {
      render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "Full screen" }));

      await waitFor(() =>
        expect(api.setNativeFullscreen).toHaveBeenCalledWith(true),
      );
      // The shell answers before the interface has drawn the answer, so
      // the button is looked for with a little patience.
      await waitFor(() =>
        expect(
          screen.getByRole("button", { name: "Leave full screen" }),
        ).toBeInTheDocument(),
      );

      await waitFor(() =>
        expect(document.querySelector("[data-native-fullscreen]")).not.toBeNull(),
      );

      // The controls must be present while in native fullscreen.
      expect(screen.getByLabelText("Seek")).toBeInTheDocument();
      expect(screen.getByLabelText("Volume")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Playback speed" })).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "Leave full screen" }),
      ).toBeInTheDocument();

      // Android rotates the device: the shell reports the fullscreen state again,
      // so the player keeps its immersive layout and its controls stay in place.
      fireEvent(
        window,
        new CustomEvent("vydrill:native-fullscreen", {
          detail: { active: true },
        }),
      );

      await waitFor(() =>
        expect(screen.getByLabelText("Seek")).toBeInTheDocument(),
      );
      expect(screen.getByLabelText("Volume")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Playback speed" })).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "Leave full screen" }),
      ).toBeInTheDocument();
    } finally {
      userAgent.mockRestore();
      api.setNativeFullscreen.mockReset();
    }
  });
});

describe("Picture-in-Picture", () => {
  it("reports when the web view cannot use it", async () => {
    const onPictureInPictureSupportChange = vi.fn();
    render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        onPictureInPictureSupportChange={onPictureInPictureSupportChange}
      />,
    );

    await waitFor(() =>
      expect(onPictureInPictureSupportChange).toHaveBeenLastCalledWith(false),
    );
    expect(
      screen.getByText("Picture-in-Picture is not available in this web view."),
    ).toBeInTheDocument();
  });

  it("uses the standard Picture-in-Picture API when it is available", async () => {
    const originalEnabled = Object.getOwnPropertyDescriptor(
      document,
      "pictureInPictureEnabled",
    );
    const originalElement = Object.getOwnPropertyDescriptor(
      document,
      "pictureInPictureElement",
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
      Object.defineProperty(HTMLVideoElement.prototype, "requestPictureInPicture", {
        configurable: true,
        writable: true,
        value: request,
      });

      const playerRef = createRef<PlayerHandle>();
      render(
        <Player
          ref={playerRef}
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          onPictureInPictureChange={onPictureInPictureChange}
        />,
      );

      await act(async () => {
        await playerRef.current?.togglePictureInPicture();
      });

      await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true),
      );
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

  it("falls back to Android's Activity when the browser PiP request fails", async () => {
    const originalEnabled = Object.getOwnPropertyDescriptor(
      document,
      "pictureInPictureEnabled",
    );
    const originalRequest = Object.getOwnPropertyDescriptor(
      HTMLVideoElement.prototype,
      "requestPictureInPicture",
    );
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    const request = vi.fn(async () => {
      throw new Error("The WebView refused Picture-in-Picture.");
    });
    api.nativePictureInPictureStatus.mockResolvedValue({
      ok: true,
      supported: true,
      active: false,
    });
    api.setNativePictureInPicture.mockImplementation(async (active: boolean) => ({
      ok: true,
      supported: true,
      active,
    }));
    const onPictureInPictureChange = vi.fn();

    try {
      Object.defineProperty(document, "pictureInPictureEnabled", {
        configurable: true,
        value: true,
      });
      Object.defineProperty(HTMLVideoElement.prototype, "requestPictureInPicture", {
        configurable: true,
        writable: true,
        value: request,
      });

      const playerRef = createRef<PlayerHandle>();
      render(
        <Player
          ref={playerRef}
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          onPictureInPictureChange={onPictureInPictureChange}
        />,
      );

      await act(async () => {
        await playerRef.current?.togglePictureInPicture();
      });

      expect(request).toHaveBeenCalledTimes(1);
      expect(api.setNativePictureInPicture).toHaveBeenLastCalledWith(true);
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true),
      );
    } finally {
      userAgent.mockRestore();
      if (originalEnabled) {
        Object.defineProperty(document, "pictureInPictureEnabled", originalEnabled);
      } else {
        Reflect.deleteProperty(document, "pictureInPictureEnabled");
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

  it("falls back to WebKit's presentation-mode API", async () => {
    const originalSupports = Object.getOwnPropertyDescriptor(
      HTMLVideoElement.prototype,
      "webkitSupportsPresentationMode",
    );
    const originalSet = Object.getOwnPropertyDescriptor(
      HTMLVideoElement.prototype,
      "webkitSetPresentationMode",
    );
    const onPictureInPictureChange = vi.fn();

    const supports = vi.fn(() => true);
    const setPresentationMode = vi.fn(function (
      this: HTMLVideoElement,
      mode: WebkitPresentationMode,
    ) {
      Object.defineProperty(this, "webkitPresentationMode", {
        configurable: true,
        value: mode,
      });
    });

    try {
      Object.defineProperty(
        HTMLVideoElement.prototype,
        "webkitSupportsPresentationMode",
        {
          configurable: true,
          writable: true,
          value: supports,
        },
      );
      Object.defineProperty(
        HTMLVideoElement.prototype,
        "webkitSetPresentationMode",
        {
          configurable: true,
          writable: true,
          value: setPresentationMode,
        },
      );

      const playerRef = createRef<PlayerHandle>();
      render(
        <Player
          ref={playerRef}
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          onPictureInPictureChange={onPictureInPictureChange}
        />,
      );

      await act(async () => {
        await playerRef.current?.togglePictureInPicture();
      });

      await waitFor(() =>
        expect(setPresentationMode).toHaveBeenCalledWith("picture-in-picture"),
      );
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true),
      );
      expect(supports).toHaveBeenCalledWith("picture-in-picture");

      // Closing WebKit's native window fires "presentationmodechanged".
      // The checkbox must follow that real state rather than stay checked.
      const video = document.querySelector("video") as HTMLVideoElement;
      Object.defineProperty(video, "webkitPresentationMode", {
        configurable: true,
        value: "inline",
      });
      fireEvent(video, new Event("webkitpresentationmodechanged"));
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(false),
      );
    } finally {
      if (originalSupports) {
        Object.defineProperty(
          HTMLVideoElement.prototype,
          "webkitSupportsPresentationMode",
          originalSupports,
        );
      } else {
        delete (HTMLVideoElement.prototype as Partial<HTMLVideoElement>)
          .webkitSupportsPresentationMode;
      }
      if (originalSet) {
        Object.defineProperty(
          HTMLVideoElement.prototype,
          "webkitSetPresentationMode",
          originalSet,
        );
      } else {
        delete (HTMLVideoElement.prototype as Partial<HTMLVideoElement>)
          .webkitSetPresentationMode;
      }
    }
  });

  it("uses Android's Activity window when the browser APIs are unavailable", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    api.nativePictureInPictureStatus.mockResolvedValue({
      ok: true,
      supported: true,
      active: false,
    });
    api.setNativePictureInPicture.mockImplementation(async (active: boolean) => ({
      ok: true,
      supported: true,
      active,
    }));
    const onPictureInPictureChange = vi.fn();
    const onPictureInPictureSupportChange = vi.fn();

    try {
      const playerRef = createRef<PlayerHandle>();
      render(
        <Player
          ref={playerRef}
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          onPictureInPictureChange={onPictureInPictureChange}
          onPictureInPictureSupportChange={onPictureInPictureSupportChange}
        />,
      );

      await waitFor(() => expect(api.nativePictureInPictureStatus).toHaveBeenCalled());
      await waitFor(() =>
        expect(onPictureInPictureSupportChange).toHaveBeenLastCalledWith(true),
      );

      await act(async () => {
        await playerRef.current?.togglePictureInPicture();
      });
      expect(api.setNativePictureInPicture).toHaveBeenLastCalledWith(true);
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true),
      );

      await act(async () => {
        await playerRef.current?.togglePictureInPicture();
      });
      expect(api.setNativePictureInPicture).toHaveBeenLastCalledWith(false);
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(false),
      );
    } finally {
      userAgent.mockRestore();
    }
  });

  it("honors the native Picture-in-Picture state injected by Android", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );
    const nativeWindow = window as Window & {
      __vydrillNativePictureInPicture?: boolean;
    };
    nativeWindow.__vydrillNativePictureInPicture = true;
    api.nativePictureInPictureStatus.mockResolvedValue({
      ok: true,
      supported: false,
      active: false,
    });
    const onPictureInPictureChange = vi.fn();

    try {
      render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          onPictureInPictureChange={onPictureInPictureChange}
        />,
      );

      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(true),
      );

      fireEvent(
        window,
        new CustomEvent("vydrill:native-picture-in-picture", {
          detail: { active: false },
        }),
      );
      await waitFor(() =>
        expect(onPictureInPictureChange).toHaveBeenLastCalledWith(false),
      );
    } finally {
      Reflect.deleteProperty(window, "__vydrillNativePictureInPicture");
      userAgent.mockRestore();
    }
  });
});

describe("Android media state", () => {
  it("reports real playback changes once and includes the session", async () => {
    const userAgent = vi
      .spyOn(window.navigator, "userAgent", "get")
      .mockReturnValue(
        "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/137.0.0.0 Mobile Safari/537.36",
      );

    try {
      const { container } = render(
        <Player
          src="/api/v1/stream/one"
          duration={600}
          startOffset={0}
          rate={1}
          onRateChange={() => undefined}
          seekMode="native"
          onSeek={() => undefined}
          sessionId="session-42"
          title="A native video"
        />,
      );
      const video = container.querySelector("video") as HTMLVideoElement;

      fireEvent.play(video);
      fireEvent.play(video);
      expect(api.setNativeMediaState).toHaveBeenCalledTimes(1);
      expect(api.setNativeMediaState).toHaveBeenLastCalledWith(
        "playing",
        "A native video",
        "session-42",
        expect.anything(),
      );

      fireEvent.pause(video);
      fireEvent.pause(video);
      expect(api.setNativeMediaState).toHaveBeenCalledTimes(2);
      expect(api.setNativeMediaState).toHaveBeenLastCalledWith(
        "paused",
        "A native video",
        "session-42",
        expect.anything(),
      );

      fireEvent.ended(video);
      expect(api.setNativeMediaState).toHaveBeenCalledTimes(3);
      expect(api.setNativeMediaState).toHaveBeenLastCalledWith(
        "stopped",
        "A native video",
        "session-42",
        expect.anything(),
      );
    } finally {
      userAgent.mockRestore();
    }
  });

  it("does not call the native media-state helper on desktop", () => {
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
        sessionId="session-42"
        title="A desktop video"
      />,
    );
    const video = container.querySelector("video") as HTMLVideoElement;

    fireEvent.play(video);

    expect(api.setNativeMediaState).not.toHaveBeenCalled();
  });
});

describe("a live stream", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** A web view that can feed a media source. */
  function stubMediaSource() {
    class FakeSourceBuffer {
      mode = "";
      addEventListener() {}
      removeEventListener() {}
      appendBuffer() {}
    }
    class FakeMediaSource {
      static isTypeSupported = vi.fn(() => true);
      readonly buffer = new FakeSourceBuffer();
      private readonly handlers = new Map<string, ((event: unknown) => void)[]>();
      addEventListener(type: string, handler: (event: unknown) => void) {
        const list = this.handlers.get(type) ?? [];
        list.push(handler);
        this.handlers.set(type, list);
      }
      removeEventListener() {}
      addSourceBuffer() {
        return this.buffer;
      }
      endOfStream() {}
    }
    vi.stubGlobal("MediaSource", FakeMediaSource);
    vi.stubGlobal("URL", {
      ...URL,
      createObjectURL: vi.fn(() => "blob:the-feed"),
      revokeObjectURL: vi.fn(),
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
      })),
    );
  }

  it("is fed through a media source, so that it can be played at any speed", async () => {
    stubMediaSource();
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        live
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBe("blob:the-feed"));
  });

  it("is read straight from the bridge when it is not live", () => {
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video.getAttribute("src")).toBe("/api/v1/stream/one");
  });

  it("is read straight from the bridge when it cannot be fed", async () => {
    // A web view without a media source cannot feed the stream.
    vi.stubGlobal("MediaSource", undefined);
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="session"
        live
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBe("/api/v1/stream/one"));
  });
});

describe("the media that follows another one", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("is started by itself once it is ready", () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    fireEvent.canPlay(video);

    expect(play).toHaveBeenCalled();
  });

  it("is left alone when the user has paused the video", () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    // The video is playing, so the button pauses it.
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    fireEvent.play(video);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(pause).toHaveBeenCalled();

    play.mockClear();
    fireEvent.canPlay(video);

    expect(play).not.toHaveBeenCalled();
  });

  it("is not started again when the video has run to its end", () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const { container } = render(
      <Player
        src="/api/v1/stream/one"
        duration={600}
        startOffset={0}
        rate={1}
        onRateChange={() => undefined}
        seekMode="native"
        onSeek={() => undefined}
      />,
    );

    const video = container.querySelector("video") as HTMLVideoElement;
    Object.defineProperty(video, "ended", { configurable: true, value: true });
    fireEvent.canPlay(video);

    expect(play).not.toHaveBeenCalled();
  });
});
