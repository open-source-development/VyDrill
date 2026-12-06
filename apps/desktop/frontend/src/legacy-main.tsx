/**
 * Entry point for Android's built-in Chromium 37 WebView.
 *
 * This file is used only by the legacy production build. The polyfills are
 * imported before the application so the first bridge request already has
 * Fetch, URLSearchParams and AbortController available.
 */
import { fetch as legacyFetch } from "whatwg-fetch";
import {
  AbortController,
  AbortSignal,
} from "abort-controller/dist/abort-controller.mjs";

import { startApp } from "@/bootstrap";
import "@/legacy.css";

/*
 * Import the Fetch implementation explicitly rather than relying only on a
 * side-effect-only package import. Rolldown can discard a side-effect-only
 * dependency whose exported values are unused, which would leave Chromium 37
 * without the Fetch API before the first bridge request.
 */
if (typeof window.fetch !== "function") {
  Object.defineProperty(window, "fetch", {
    configurable: true,
    value: legacyFetch,
  });
}

if (!("AbortController" in window)) {
  Object.defineProperty(window, "AbortController", {
    configurable: true,
    value: AbortController,
  });
}
if (!("AbortSignal" in window)) {
  Object.defineProperty(window, "AbortSignal", {
    configurable: true,
    value: AbortSignal,
  });
}
/* Chromium 37 predates Element.closest(). */
if (!Element.prototype.closest) {
  Element.prototype.closest = function closest(this: Element, selector: string) {
    if (this.matches(selector)) return this;
    const parent = this.parentElement;
    return parent ? parent.closest(selector) : null;
  };
}

void startApp();
