/**
 * The page shown when the local VyDrill service cannot be reached.
 *
 * The native window and a normal browser load the same production interface
 * from the same local bridge. This screen is only a connection failure state;
 * it is not a reduced browser application.
 */

import { MonitorDown } from "lucide-react";

export function ServiceUnavailable({ checking = false }: { checking?: boolean }) {
  return (
    <main className="flex min-h-full items-center justify-center bg-background p-6 text-text">
      <section className="w-full max-w-md rounded-2xl border border-border bg-surface p-7 text-center shadow-[var(--shadow)]">
        <img
          src="/mark-light.png"
          alt=""
          className="mx-auto h-12 w-auto object-contain"
        />
        <h1 className="mt-5 text-lg font-semibold tracking-tight">
          {checking ? "Connecting to VyDrill…" : "VyDrill service unavailable"}
        </h1>
        <p className="mx-auto mt-2 max-w-sm text-sm leading-relaxed text-muted">
          {checking
            ? "Checking the local VyDrill service."
            : "The local VyDrill service is not responding. Make sure the application is running, then reload this page."}
        </p>
        {!checking ? (
          <div className="mx-auto mt-5 flex w-fit items-center gap-2 rounded-lg bg-surface-sunken px-3 py-2 text-xs text-muted">
            <MonitorDown className="size-4" aria-hidden />
            Desktop and browser use the same local service
          </div>
        ) : null}
      </section>
    </main>
  );
}
