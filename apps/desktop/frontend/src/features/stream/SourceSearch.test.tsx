/** Tests for the integrated source-search panel. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { SourceSearch } from "@/features/stream/SourceSearch";

const api = vi.hoisted(() => ({
  searchSources: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({ api }));

const RESULT = {
  source_key: "abc123",
  title: "A search result",
  url: "https://www.youtube.com/watch?v=abc123",
  adapter_key: "youtube",
  creator: "A channel",
  description: "A description",
  duration: 125,
  thumbnail: null,
  upload_date: null,
  view_count: 100,
  available: true,
  live_status: "not_live",
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("the source-search panel", () => {
  it("submits a trimmed query and hands the chosen result back", async () => {
    api.searchSources.mockResolvedValue({ results: [RESULT] });
    const onSelect = vi.fn();
    render(<SourceSearch onSelect={onSelect} />);

    fireEvent.change(screen.getByLabelText("Search YouTube"), {
      target: { value: "  lofi beats  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() =>
      expect(api.searchSources).toHaveBeenCalledWith("lofi beats", 20),
    );
    const result = await screen.findByRole("button", { name: "Inspect A search result" });
    fireEvent.click(result);

    expect(onSelect).toHaveBeenCalledWith(RESULT);
  });

  it("collapses the result list as soon as a result is chosen", async () => {
    api.searchSources.mockResolvedValue({ results: [RESULT] });
    let finishInspection: (() => void) | null = null;
    const onSelect = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finishInspection = resolve;
        }),
    );
    render(<SourceSearch onSelect={onSelect} />);

    fireEvent.change(screen.getByLabelText("Search YouTube"), {
      target: { value: "lofi beats" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(await screen.findByRole("button", { name: "Inspect A search result" }));

    // The long list is gone while the inspection is still running, so the
    // phone does not keep looking as if the search itself never finished.
    expect(screen.getByText("Selected video")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Inspect A search result" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /inspecting/i })).toBeDisabled();

    await act(async () => {
      finishInspection?.();
    });
    expect(await screen.findByRole("button", { name: /choose another/i })).toBeEnabled();
  });

  it("shows a loading state while the search is running", async () => {
    let resolveSearch: ((value: { results: typeof RESULT[] }) => void) | null = null;
    api.searchSources.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSearch = resolve;
        }),
    );
    render(<SourceSearch onSelect={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Search YouTube"), {
      target: { value: "lofi beats" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Searching YouTube");

    await act(async () => {
      resolveSearch?.({ results: [] });
    });
    await screen.findByText("No videos found");
  });

  it("shows an empty state when nothing matches", async () => {
    api.searchSources.mockResolvedValue({ results: [] });
    render(<SourceSearch onSelect={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Search YouTube"), {
      target: { value: "nothing matches this" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText("No videos found")).toBeInTheDocument();
  });

  it("limits a search query to the length accepted by the engine", async () => {
    api.searchSources.mockResolvedValue({ results: [] });
    render(<SourceSearch onSelect={vi.fn()} />);

    const input = screen.getByLabelText("Search YouTube");
    fireEvent.change(input, { target: { value: "x".repeat(600) } });

    expect(input).toHaveValue("x".repeat(500));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => expect(api.searchSources).toHaveBeenCalledTimes(1));
    const [query, limit] = api.searchSources.mock.calls[0];
    expect(query).toHaveLength(500);
    expect(limit).toBe(20);
  });

  it("keeps the newest search answer when an older one arrives late", async () => {
    let resolveFirst:
      | ((value: { results: typeof RESULT[] }) => void)
      | null = null;
    let resolveSecond:
      | ((value: { results: typeof RESULT[] }) => void)
      | null = null;
    api.searchSources.mockImplementation(
      () =>
        new Promise((resolve) => {
          if (api.searchSources.mock.calls.length === 1) resolveFirst = resolve;
          else resolveSecond = resolve;
        }),
    );
    render(<SourceSearch onSelect={vi.fn()} />);

    const input = screen.getByLabelText("Search YouTube");
    fireEvent.change(input, { target: { value: "first search" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.change(input, { target: { value: "second search" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    const newer = { ...RESULT, source_key: "new", title: "The newer result" };
    await act(async () => {
      resolveSecond?.({ results: [newer] });
    });
    expect(
      await screen.findByRole("button", { name: "Inspect The newer result" }),
    ).toBeInTheDocument();

    const older = { ...RESULT, source_key: "old", title: "The older result" };
    await act(async () => {
      resolveFirst?.({ results: [older] });
    });
    expect(
      screen.queryByRole("button", { name: "Inspect The older result" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Inspect The newer result" }),
    ).toBeInTheDocument();
  });

  it("shows an error and lets the user retry", async () => {
    api.searchSources
      .mockRejectedValueOnce(new Error("Search is temporarily unavailable."))
      .mockResolvedValueOnce({ results: [RESULT] });
    render(<SourceSearch onSelect={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Search YouTube"), {
      target: { value: "lofi beats" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText("Search is temporarily unavailable.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(api.searchSources).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("button", { name: "Inspect A search result" })).toBeInTheDocument();
  });
});
