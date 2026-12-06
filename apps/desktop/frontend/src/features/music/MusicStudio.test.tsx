import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { MusicStudio } from "./MusicStudio";

/** The player the studio is given. */
function player(overrides: Partial<React.ComponentProps<typeof MusicStudio>> = {}) {
  return {
    position: 12,
    onSeek: vi.fn(),
    getMediaElement: () => null,
    rate: 1,
    onRateChange: vi.fn(),
    playing: true,
    studioUrl: null,
    ...overrides,
  };
}

describe("the music studio", () => {
  it("shows the three sections", () => {
    render(<MusicStudio {...player()} />);
    expect(screen.getByRole("tab", { name: /deck/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /studio/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /practice/i })).toBeInTheDocument();
  });

  it("shows the key lock and the loop of the deck", () => {
    render(<MusicStudio {...player()} />);
    expect(screen.getByText(/key lock/i)).toBeInTheDocument();
    expect(screen.getByText(/set the loop start/i)).toBeInTheDocument();
  });

  it("moves the tempo of the player", () => {
    const onRateChange = vi.fn();
    render(<MusicStudio {...player({ onRateChange })} />);
    const slider = screen.getByLabelText(/playback speed/i);
    fireEvent.change(slider, { target: { value: "1.25" } });
    expect(onRateChange).toHaveBeenCalledWith(1.25);
  });

  it("remembers a cue point and comes back to it", () => {
    const onSeek = vi.fn();
    render(<MusicStudio {...player({ onSeek })} />);
    fireEvent.click(screen.getByText("Set A"));
    fireEvent.click(screen.getByText(/^A ·/));
    expect(onSeek).toHaveBeenCalledWith(12);
  });

  it("says that the studio needs a track", () => {
    render(<MusicStudio {...player()} />);
    fireEvent.click(screen.getByRole("tab", { name: /studio/i }));
    expect(screen.getByRole("button", { name: /read the track/i })).toBeDisabled();
    expect(screen.getByText(/start the music first/i)).toBeInTheDocument();
  });

  it("offers the ear training and the metronome", () => {
    render(<MusicStudio {...player()} />);
    fireEvent.click(screen.getByRole("tab", { name: /practice/i }));
    expect(screen.getByText(/ear training/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /start the metronome/i })).toBeInTheDocument();
  });
});
