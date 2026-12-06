/**
 * The right-click menu and the Paste button.
 *
 * The web view the application runs in has **no context menu of its own**:
 * the native toolkits' right-click menus are either disabled or empty, so
 * the mouse cannot paste at all and the keyboard shortcut is the only way
 * in. These components supply what the web view does not.
 */

import { useCallback, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardPaste,
  Copy,
  Scissors,
  Undo2,
} from "lucide-react";

import { Button } from "@/components/ui";
import {
  insertAtCaret,
  readClipboardText,
  textToCopy,
  writeClipboardText,
} from "@/lib/clipboard";
import type { PasteMenuState } from "@/hooks/usePasteMenu";

/** A short message shown after a clipboard action. */
interface ClipboardFeedback {
  tone: "success" | "error" | "neutral";
  message: string;
}

/** Turn an unknown failure into a message the user can act on. */
function failureMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "The clipboard operation failed. Try again.";
}

/**
 * The right-click menu of a text field.
 *
 * It carries the entries every text field has — Undo, Cut, Copy, Paste and
 * Select all — so that the mouse behaves the way the user expects. Copy
 * and Paste use the operating system's native clipboard through the engine.
 */
export function PasteMenu({
  state,
  onClose,
}: {
  state: PasteMenuState;
  onClose: () => void;
}) {
  const [feedback, setFeedback] = useState<ClipboardFeedback | null>(null);

  const copy = useCallback(async () => {
    setFeedback(null);
    const text = textToCopy(state.field);
    if (!text) {
      setFeedback({ tone: "neutral", message: "There is nothing to copy." });
      return;
    }
    try {
      await writeClipboardText(text);
      setFeedback({ tone: "success", message: "Copied to the clipboard." });
    } catch (error) {
      setFeedback({ tone: "error", message: failureMessage(error) });
    }
  }, [state.field]);

  const paste = useCallback(async () => {
    setFeedback(null);
    try {
      const text = await readClipboardText();
      if (!text) {
        setFeedback({ tone: "neutral", message: "The clipboard is empty." });
        return;
      }
      insertAtCaret(state.field, text, state.onChange);
      onClose();
    } catch (error) {
      setFeedback({ tone: "error", message: failureMessage(error) });
    }
  }, [onClose, state]);

  return (
    <div
      data-paste-menu
      role="menu"
      aria-label="Text editing"
      className="fixed z-50 min-w-44 max-w-[calc(100vw-1rem)] overflow-hidden rounded-lg border border-border bg-surface py-1 shadow-lg"
      style={{ left: `${state.x}px`, top: `${state.y}px` }}
      onContextMenu={(event) => event.preventDefault()}
    >
      <MenuItem
        label="Undo"
        icon={<Undo2 className="size-3.5" aria-hidden />}
        onClick={() => {
          state.field.focus();
          document.execCommand("undo");
          onClose();
        }}
      />
      <MenuItem
        label="Cut"
        icon={<Scissors className="size-3.5" aria-hidden />}
        onClick={() => {
          state.field.focus();
          document.execCommand("cut");
          onClose();
        }}
      />
      <MenuItem
        label="Copy"
        icon={<Copy className="size-3.5" aria-hidden />}
        onClick={() => void copy()}
      />
      <MenuItem
        label="Paste"
        icon={<ClipboardPaste className="size-3.5" aria-hidden />}
        onClick={() => void paste()}
      />
      <MenuItem
        label="Select all"
        icon={<span className="size-3.5" aria-hidden />}
        onClick={() => {
          state.field.focus();
          state.field.select();
          onClose();
        }}
      />
      {feedback ? <ClipboardMessage feedback={feedback} /> : null}
    </div>
  );
}

/** The result of a clipboard action, visible without hiding the menu. */
function ClipboardMessage({ feedback }: { feedback: ClipboardFeedback }) {
  const isError = feedback.tone === "error";
  const isSuccess = feedback.tone === "success";
  return (
    <div
      role={isError ? "alert" : "status"}
      aria-live="polite"
      className={[
        "mx-1 mt-1 flex items-start gap-1.5 rounded-md border px-2 py-1.5 text-[11px] leading-4",
        isError
          ? "border-error/30 bg-error-soft text-error"
          : isSuccess
            ? "border-success/30 bg-success-soft text-success"
            : "border-border bg-surface-sunken text-muted",
      ].join(" ")}
    >
      {isError ? (
        <AlertTriangle className="mt-px size-3 shrink-0" aria-hidden />
      ) : isSuccess ? (
        <CheckCircle2 className="mt-px size-3 shrink-0" aria-hidden />
      ) : null}
      <span>{feedback.message}</span>
    </div>
  );
}

/** One entry of the right-click menu. */
function MenuItem({
  label,
  icon,
  onClick,
}: {
  label: string;
  icon: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-text transition-colors hover:bg-primary-soft hover:text-primary"
    >
      <span className="flex size-3.5 items-center justify-center text-muted">{icon}</span>
      {label}
    </button>
  );
}

/**
 * A button that pastes the clipboard into a field.
 *
 * It is the mouse's way into the field, and it works even when the web
 * view's own clipboard access is refused. Success, an empty clipboard and
 * a failed operation are all reported visibly.
 */
export function PasteButton({
  onPaste,
  disabled,
  title = "Paste from the clipboard",
}: {
  onPaste: (text: string) => void;
  disabled?: boolean;
  title?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<ClipboardFeedback | null>(null);

  const run = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const text = await readClipboardText();
      if (!text) {
        setFeedback({ tone: "neutral", message: "The clipboard is empty." });
        return;
      }
      onPaste(text);
      setFeedback({ tone: "success", message: "Pasted." });
    } catch (error) {
      setFeedback({ tone: "error", message: failureMessage(error) });
    } finally {
      setBusy(false);
    }
  }, [busy, onPaste]);

  return (
    <span className="relative flex shrink-0">
      <Button
        variant="ghost"
        size="icon"
        title={title}
        aria-label={title}
        disabled={disabled || busy}
        onClick={() => void run()}
        className="shrink-0"
      >
        <ClipboardPaste className="size-4" aria-hidden />
      </Button>
      {feedback ? (
        <span
          role={feedback.tone === "error" ? "alert" : "status"}
          aria-live="polite"
          className={[
            "absolute right-0 top-full z-50 mt-1 w-52 rounded-lg border px-2.5 py-2 text-left text-[11px] leading-4 shadow-lg",
            feedback.tone === "error"
              ? "border-error/30 bg-error-soft text-error"
              : feedback.tone === "success"
                ? "border-success/30 bg-success-soft text-success"
                : "border-border bg-surface text-muted",
          ].join(" ")}
        >
          {feedback.message}
        </span>
      ) : null}
    </span>
  );
}
