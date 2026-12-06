/**
 * Tests for the mouse's way into a text field.
 *
 * The web view the application runs in has no context menu of its own, so
 * the mouse could not paste at all. These tests pin the two ways the mouse
 * now has: the **Paste button** beside the field, and the **right-click
 * menu** the web view does not supply.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";

import { PasteButton } from "@/components/PasteMenu";
import { UrlInput } from "@/components/JobBits";
import { insertAtCaret } from "@/lib/clipboard";
import { api } from "@/services/ipc";

/** The clipboard's answer for the tests that do not care. */
function clipboard(text: string) {
  return vi.spyOn(api, "readClipboardText").mockResolvedValue({ ok: true, text });
}

/** The native clipboard writer's answer. */
function clipboardWriter() {
  return vi.spyOn(api, "writeClipboardText").mockResolvedValue({ ok: true });
}

describe("the paste button", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("puts the clipboard into the field", async () => {
    clipboard("https://www.youtube.com/watch?v=jNQXAC9IVRw");
    const onPaste = vi.fn();

    render(<PasteButton onPaste={onPaste} />);
    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    await waitFor(() => {
      expect(onPaste).toHaveBeenCalledWith("https://www.youtube.com/watch?v=jNQXAC9IVRw");
    });
  });

  it("asks the engine rather than the web view", async () => {
    const spy = clipboard("hello");
    render(<PasteButton onPaste={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    await waitFor(() => expect(spy).toHaveBeenCalled());
  });

  it("reports an empty clipboard instead of silently doing nothing", async () => {
    clipboard("");
    const onPaste = vi.fn();

    render(<PasteButton onPaste={onPaste} />);
    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    expect(await screen.findByRole("status")).toHaveTextContent("The clipboard is empty.");
    expect(onPaste).not.toHaveBeenCalled();
  });

  it("shows an actionable error when the clipboard cannot be read", async () => {
    vi.spyOn(api, "readClipboardText").mockRejectedValue(new Error("bridge down"));

    render(<PasteButton onPaste={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The clipboard could not be read",
    );
  });

  it("is disabled when the field is disabled", () => {
    render(<PasteButton onPaste={vi.fn()} disabled />);
    expect(screen.getByRole("button", { name: /paste from the clipboard/i })).toBeDisabled();
  });
});

describe("the right-click menu", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("offers the entries every text field has", () => {
    render(<UrlInput value="" onChange={vi.fn()} onSubmit={vi.fn()} />);

    fireEvent.contextMenu(screen.getByLabelText("Source URL"));

    const menu = screen.getByRole("menu");
    expect(menu).toBeInTheDocument();
    const labels = screen.getAllByRole("menuitem").map((item) => item.textContent?.trim());
    expect(labels).toEqual(["Undo", "Cut", "Copy", "Paste", "Select all"]);
  });

  it("does not show the browser's own menu", () => {
    render(<UrlInput value="" onChange={vi.fn()} onSubmit={vi.fn()} />);

    const event = fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    // The event was prevented, so the web view's own menu never appears.
    expect(event).toBe(false);
  });

  it("pastes the clipboard into the field", async () => {
    clipboard("https://example.test/video");
    const onChange = vi.fn();

    render(<UrlInput value="" onChange={onChange} onSubmit={vi.fn()} />);
    fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Paste" }));

    await waitFor(() => {
      expect(onChange).toHaveBeenCalledWith("https://example.test/video");
    });
  });

  it("copies the field through the native clipboard", async () => {
    const writer = clipboardWriter();
    render(
      <UrlInput
        value="https://example.test/video"
        onChange={vi.fn()}
        onSubmit={vi.fn()}
      />,
    );

    fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Copy" }));

    await waitFor(() =>
      expect(writer).toHaveBeenCalledWith("https://example.test/video"),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Copied to the clipboard.",
    );
  });

  it("shows an actionable error when copying fails", async () => {
    vi.spyOn(api, "writeClipboardText").mockRejectedValue(new Error("denied"));
    render(
      <UrlInput value="https://example.test/video" onChange={vi.fn()} onSubmit={vi.fn()} />,
    );

    fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Copy" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The text could not be copied",
    );
  });

  it("shows an actionable error when pasting fails", async () => {
    vi.spyOn(api, "readClipboardText").mockRejectedValue(new Error("denied"));
    render(<UrlInput value="" onChange={vi.fn()} onSubmit={vi.fn()} />);

    fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Paste" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The clipboard could not be read",
    );
  });

  it("closes on Escape", () => {
    render(<UrlInput value="" onChange={vi.fn()} onSubmit={vi.fn()} />);

    fireEvent.contextMenu(screen.getByLabelText("Source URL"));
    expect(screen.getByRole("menu")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});

describe("the Android text-selection menu", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("does not suppress Android's native Copy, Cut and Paste menu", () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 (Linux; Android 12; Pixel 6) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
    );

    render(<UrlInput value="" onChange={vi.fn()} onSubmit={vi.fn()} />);
    const event = fireEvent.contextMenu(screen.getByLabelText("Source URL"));

    // An unprevented context-menu event lets the WebView show Android's own
    // selection menu instead of replacing it with VyDrill's desktop menu.
    expect(event).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("keeps the explicit Paste button available on Android", async () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 (Linux; Android 12; Pixel 6) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
    );
    clipboard("https://example.test/android");
    const onPaste = vi.fn();

    render(<PasteButton onPaste={onPaste} />);
    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    await waitFor(() => {
      expect(onPaste).toHaveBeenCalledWith("https://example.test/android");
    });
  });
});

describe("insertAtCaret", () => {
  beforeEach(() => {
    // The caret is put back after the field re-renders.
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 0;
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("inserts where the caret is, not at the end", () => {
    const field = document.createElement("input");
    field.value = "https://example.test/";
    field.setSelectionRange(field.value.length, field.value.length);
    const onChange = vi.fn();

    insertAtCaret(field, "watch?v=1", onChange);

    expect(onChange).toHaveBeenCalledWith("https://example.test/watch?v=1");
  });

  it("replaces the selected text", () => {
    const field = document.createElement("input");
    field.value = "hello world";
    field.setSelectionRange(0, 5);
    const onChange = vi.fn();

    insertAtCaret(field, "goodbye", onChange);

    expect(onChange).toHaveBeenCalledWith("goodbye world");
  });

  it("puts the caret after the inserted text", () => {
    const field = document.createElement("input");
    field.value = "ab";
    field.setSelectionRange(1, 1);
    // The field is a controlled input, so the change handler is what puts
    // the new value into it.
    const onChange = (value: string) => {
      field.value = value;
    };

    insertAtCaret(field, "XY", onChange);

    // The caret was between the two letters.
    expect(field.value).toBe("aXYb");
    expect(field.selectionStart).toBe(3);
    expect(field.selectionEnd).toBe(3);
  });
});

describe("the URL field and the mouse", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("takes the clipboard through the paste button as well", async () => {
    clipboard("https://example.test/from-the-button");

    function Harness() {
      const [value, setValue] = useState("");
      return <UrlInput value={value} onChange={setValue} onSubmit={() => {}} />;
    }

    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: /paste from the clipboard/i }));

    await waitFor(() => {
      expect(screen.getByLabelText("Source URL")).toHaveValue("https://example.test/from-the-button");
    });
  });
});
