/**
 * Reading the clipboard and putting text into a field.
 *
 * The web view the application runs in has **no context menu of its own**:
 * the native toolkits' right-click menus are either disabled or empty, so
 * the mouse cannot paste at all and the keyboard shortcut is the only way
 * in. For a field whose whole purpose is to receive a URL somebody copied
 * in another application, that is a poor answer.
 *
 * The clipboard is reached through the engine rather than through the web
 * view's own API: the web view's clipboard access is a permission the
 * browser may refuse, and the engine can always ask the operating system.
 * The browser API remains a fallback for a normal local browser whose
 * engine is temporarily unavailable.
 */

import { api } from "@/services/ipc";

/** A text field the clipboard can be pasted into. */
export type TextField = HTMLInputElement | HTMLTextAreaElement;

/** A clipboard operation that neither the engine nor the browser could do. */
export class ClipboardError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ClipboardError";
  }
}

/**
 * Read the text on the clipboard.
 *
 * An empty string means the clipboard was read successfully and is empty.
 * A rejected promise means the clipboard could not be read at all; callers
 * must show that failure instead of silently doing nothing.
 */
export async function readClipboardText(): Promise<string> {
  try {
    const result = await api.readClipboardText();
    if (result.ok) return result.text;
  } catch {
    // The engine could not be reached; the web view may still know.
  }

  try {
    const navigatorClipboard = navigator.clipboard;
    if (navigatorClipboard?.readText) {
      return await navigatorClipboard.readText();
    }
  } catch {
    // The web view refused as well.
  }

  throw new ClipboardError(
    "The clipboard could not be read. Copy the link in another app, then tap Paste again.",
  );
}

/**
 * Put text on the system clipboard.
 *
 * The native engine path is attempted first because it is the only one that
 * works in every supported Android WebView. A modern browser is allowed to
 * handle the operation itself when the engine cannot be reached.
 */
export async function writeClipboardText(text: string): Promise<void> {
  try {
    const result = await api.writeClipboardText(text);
    if (result.ok) return;
  } catch {
    // The engine could not be reached; the web view may still know.
  }

  try {
    const navigatorClipboard = navigator.clipboard;
    if (navigatorClipboard?.writeText) {
      await navigatorClipboard.writeText(text);
      return;
    }
  } catch {
    // The web view refused as well.
  }

  throw new ClipboardError(
    "The text could not be copied. Check that VyDrill has clipboard access, then try again.",
  );
}

/**
 * Return the text that a Copy command should put on the clipboard.
 *
 * A selection is copied when there is one. With no selection, the whole
 * field is copied: that is more useful in a URL field than silently
 * replacing the user's clipboard with nothing.
 */
export function textToCopy(field: TextField): string {
  const start = field.selectionStart ?? 0;
  const end = field.selectionEnd ?? start;
  if (end > start) return field.value.slice(start, end);
  return field.value;
}

/**
 * Insert text into a field where the caret is.
 *
 * The field is a controlled React input, so the value has to be changed
 * through the change handler rather than by assigning to ``value`` — the
 * caret is put back afterwards, because React re-renders the field and the
 * browser would otherwise leave it at the end.
 */
export function insertAtCaret(
  field: TextField,
  text: string,
  onChange: (value: string) => void,
): void {
  const start = field.selectionStart ?? field.value.length;
  const end = field.selectionEnd ?? start;
  const next = field.value.slice(0, start) + text + field.value.slice(end);

  onChange(next);

  const caret = start + text.length;
  window.requestAnimationFrame(() => {
    field.focus();
    try {
      field.setSelectionRange(caret, caret);
    } catch {
      // Some input types refuse a selection range; the caret stays put.
    }
  });
}
