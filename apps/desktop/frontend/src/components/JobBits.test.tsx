/**
 * Tests for the job row.
 *
 * A download that has finished has to be findable again, so the row offers
 * a button that opens the folder the files were written into. For a
 * playlist that is the only way to see all the files at once, because they
 * are one job with many children.
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { JobRow } from "@/components/JobBits";
import type { Job } from "@/types";

const api = vi.hoisted(() => ({
  reveal: vi.fn(),
}));

vi.mock("@/services/ipc", () => ({
  api,
}));

function job(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-1",
    state: "COMPLETED",
    priority: "NORMAL",
    config: {
      url: "https://example.test/playlist",
      output_dir: "/home/person/Downloads",
      container: "mp4",
      processing_mode: "MERGE",
    },
    item_id: null,
    parent_job_id: null,
    source_key: null,
    title: "A playlist",
    attempt_no: 1,
    percent: 100,
    speed: null,
    eta: null,
    error_code: null,
    error_message: null,
    created_at: 0,
    updated_at: 0,
    ...overrides,
  };
}

describe("the job row", () => {
  it("opens the folder the downloads went into", () => {
    api.reveal.mockResolvedValue({ ok: true });
    render(<JobRow job={job()} />);

    const button = screen.getByRole("button", { name: "Open the download folder" });
    fireEvent.click(button);

    expect(api.reveal).toHaveBeenCalledWith("/home/person/Downloads");
  });

  it("shows the folder as a path that can be clicked too", () => {
    api.reveal.mockResolvedValue({ ok: true });
    render(<JobRow job={job()} />);

    const path = screen.getByText("/home/person/Downloads");
    fireEvent.click(path);

    expect(api.reveal).toHaveBeenCalledWith("/home/person/Downloads");
  });

  it("has no folder button when the job names no folder", () => {
    render(<JobRow job={job({ config: null })} />);

    expect(
      screen.queryByRole("button", { name: "Open the download folder" }),
    ).not.toBeInTheDocument();
  });
});
