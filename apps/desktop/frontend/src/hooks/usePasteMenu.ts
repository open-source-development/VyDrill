/**
 * The right-click menu that the web view does not provide.
 *
 * The menu itself is in `components/PasteMenu`; this hook owns where it is
 * shown, which field it acts on, and when it closes.
 */

import { createElement, useCallback, useEffect, useState } from "react";

import { PasteMenu } from "@/components/PasteMenu";
import type { TextField } from "@/lib/clipboard";

/**
 * Whether this is a touch-first Android WebView.
 *
 * Android already provides the operating system's own selection menu with
 * Copy, Cut and Paste.  Replacing it with the desktop right-click menu hides
 * the actions people expect from a long press and makes the tiny Paste button
 * the only way to paste.  On touch devices the native menu is therefore left
 * alone, while the explicit Paste button remains available everywhere.
 */
export function usesNativeTextMenu(): boolean {
  if (typeof navigator === "undefined") return false;
  if (/Android/i.test(navigator.userAgent || "")) return true;
  try {
    if (typeof window.matchMedia === "function") {
      return window.matchMedia("(pointer: coarse)").matches;
    }
  } catch {
    // A restricted web view may not expose media queries.
  }
  return false;
}

/** Where the menu is shown, and the field it acts on. */
export interface PasteMenuState {
  x: number;
  y: number;
  field: TextField;
  onChange: (value: string) => void;
}

/**
 * A right-click menu for a text field.
 *
 * The hook returns the menu itself and a handler that opens it, so a field
 * can use it without knowing anything about the menu.
 */
export function usePasteMenu() {
  const [state, setState] = useState<PasteMenuState | null>(null);

  const close = useCallback(() => setState(null), []);

  const open = useCallback(
    (event: React.MouseEvent<TextField>, onChange: (value: string) => void) => {
      // Android's own selection menu is the expected interaction for a long
      // press. Do not suppress it: the native menu can paste into a field
      // even when the engine's explicit Paste button is not noticed.
      if (usesNativeTextMenu()) return;

      event.preventDefault();
      // Keep the menu inside a small desktop window. Its size is fixed by
      // the component, so the pointer position is clamped before the menu
      // is placed rather than allowing it to open beyond the window edge.
      const margin = 8;
      const menuWidth = 192;
      const menuHeight = 224;
      const x = Math.max(
        margin,
        Math.min(event.clientX, window.innerWidth - menuWidth - margin),
      );
      const y = Math.max(
        margin,
        Math.min(event.clientY, window.innerHeight - menuHeight - margin),
      );
      setState({ x, y, field: event.currentTarget, onChange });
    },
    [],
  );

  // Close the menu when the user clicks elsewhere or presses Escape.
  useEffect(() => {
    if (!state) return;

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("[data-paste-menu]")) return;
      close();
    };

    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("resize", close);
    };
  }, [state, close]);

  return {
    /** Open the menu for a field. */
    open,
    /** Close the menu. */
    close,
    /** The menu itself, or nothing when it is not showing. */
    menu: state ? createElement(PasteMenu, { state, onClose: close }) : null,
  };
}
