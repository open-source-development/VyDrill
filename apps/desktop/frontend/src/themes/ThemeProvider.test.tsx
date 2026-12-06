import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ThemeProvider } from "./ThemeProvider";

describe("ThemeProvider", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uses the legacy MediaQueryList listener API when necessary", () => {
    const addListener = vi.fn();
    const removeListener = vi.fn();
    vi.spyOn(window, "matchMedia").mockImplementation(
      () =>
        ({
          matches: false,
          media: "(prefers-color-scheme: dark)",
          onchange: null,
          addListener,
          removeListener,
          dispatchEvent: () => false,
        }) as unknown as MediaQueryList,
    );

    const view = render(
      <ThemeProvider>
        <div>Theme content</div>
      </ThemeProvider>,
    );

    expect(addListener).toHaveBeenCalledTimes(1);
    view.unmount();
    expect(removeListener).toHaveBeenCalledTimes(1);
  });
});
