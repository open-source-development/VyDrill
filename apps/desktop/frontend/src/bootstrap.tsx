import React from "react";
import ReactDOM from "react-dom/client";

import { App } from "@/app/App";
import { ServiceUnavailable } from "@/app/ServiceUnavailable";
import { api } from "@/services/ipc";
import { ThemeProvider } from "@/themes/ThemeProvider";
import "@/index.css";

const root = ReactDOM.createRoot(document.getElementById("root")!);

/**
 * Start when the local VyDrill service is present.
 *
 * The native window and a normal browser load this same production bundle
 * and use the same local engine. There is no mock backend or separate browser
 * implementation; a failure here means the shared service is not responding.
 */
export async function startApp() {
  root.render(
    <React.StrictMode>
      <ThemeProvider>
        <ServiceUnavailable checking />
      </ThemeProvider>
    </React.StrictMode>,
  );

  try {
    await api.status();
  } catch {
    root.render(
      <React.StrictMode>
        <ThemeProvider>
          <ServiceUnavailable />
        </ThemeProvider>
      </React.StrictMode>,
    );
    return;
  }

  root.render(
    <React.StrictMode>
      <ThemeProvider>
        <App />
      </ThemeProvider>
    </React.StrictMode>,
  );
}
