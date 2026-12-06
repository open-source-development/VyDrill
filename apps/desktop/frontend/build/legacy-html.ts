/**
 * Remove the `crossorigin` attribute from legacy-page assets.
 *
 * Chromium 37 has a long-standing same-origin bug: a script or stylesheet
 * marked `crossorigin` is fetched in CORS mode and omits the session cookie,
 * even when its URL has the same origin as the page.  VyDrill's loopback
 * bridge protects its static assets with that cookie, so the attribute makes
 * the Android 5 interface load a 401 response and remain blank.
 */
export function removeLegacyCrossOriginAttributes(html: string): string {
  return html.replace(
    /\s+crossorigin(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?/gi,
    "",
  );
}
