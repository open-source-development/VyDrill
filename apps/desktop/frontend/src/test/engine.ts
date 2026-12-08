/**
 * A test-only harness for the real VyDrill engine and its desktop bridge.
 *
 * The frontend never talks to the engine directly. It sends allowlisted
 * commands to the **desktop bridge** — a loopback-only HTTP service that the
 * Python shell runs beside the user interface — and receives job events over a
 * server-sent-event stream.
 *
 * This module exercises that genuine path instead of mocking it:
 *
 * 1. :class:`EngineClient` starts the actual Python engine exactly as the
 *    shell does and speaks the same newline-delimited JSON protocol;
 * 2. :func:`mountBridge` adapts that engine to the bridge's HTTP shape by
 *    patching ``fetch`` and ``EventSource``, so the component under test
 *    performs exactly the ``fetch('/api/v1/<command>')`` calls it performs in
 *    production and never learns that it is running inside a test.
 *
 * The engine's data and config roots are redirected to a scratch directory via
 * the XDG base directory variables, so a test run never touches the user's
 * real library.
 */

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface, type Interface } from "node:readline";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

export interface EngineError {
  code: string;
  message: string;
  retryable: boolean;
  correlation_id?: string;
}

export interface EngineResponse<T = unknown> {
  ok: boolean;
  payload?: T;
  error?: EngineError;
}

/** An unsolicited event pushed by the engine. */
export interface EngineEvent {
  type: string;
  payload: Record<string, unknown>;
}

/**
 * The failure codes that belong to the machine rather than to the product.
 *
 * A bot challenge, a rate limit or a dead network says nothing about the
 * code under test — a shared CI runner has no residential IP address, and
 * YouTube answers such an address with a bot-confirmation challenge instead
 * of the media's metadata. Every other code is a genuine fault.
 *
 * `SOURCE_ACCESS_RESTRICTED` belongs here as well. The live test inspects a
 * *public* video, so a sign-in requirement for it can only mean that the
 * source refused the machine rather than that the media is withheld. The
 * engine's own tests pin the difference between a bot challenge and a real
 * access restriction, so the distinction is not lost by skipping here.
 */
export const ENVIRONMENT_FAILURE_CODES: ReadonlySet<string> = new Set([
  "SOURCE_CHALLENGE_FAILED",
  "SOURCE_ACCESS_RESTRICTED",
  "SOURCE_RATE_LIMITED",
  "SOURCE_UNAVAILABLE",
  "NETWORK_ERROR",
  "NETWORK_TIMEOUT",
  "NETWORK_CONNECTION_FAILED",
]);

/** Whether a failure code belongs to the machine rather than to the product. */
export function isEnvironmentFailure(code: string | null | undefined): boolean {
  return typeof code === "string" && ENVIRONMENT_FAILURE_CODES.has(code);
}

interface Pending {
  resolve: (response: EngineResponse) => void;
  reject: (error: Error) => void;
}

/**
 * Locate the engine source tree by walking up from this file until a
 * `backend/vydrill_engine` package is found. Walking beats a hard-coded
 * relative path because the test may run from the package root or from a
 * different working directory.
 */
function findBackendRoot(): string {
  let current = resolve(__dirname);

  for (let depth = 0; depth < 10; depth += 1) {
    const candidate = join(current, "backend");
    if (existsSync(join(candidate, "vydrill_engine", "__main__.py"))) {
      return candidate;
    }
    const parent = dirname(current);
    if (parent === current) break;
    current = parent;
  }

  throw new Error(`could not find the backend package above ${__dirname}`);
}

/** Where the engine source tree lives. */
const BACKEND_ROOT = findBackendRoot();

/**
 * The interpreter used to run the engine.
 *
 * The repository's development virtual environment is preferred; a system
 * interpreter is the fallback so the suite also runs on a machine where the
 * virtual environment has not been created.
 */
function findPython(): string {
  const candidates =
    process.platform === "win32"
      ? [join(BACKEND_ROOT, ".venv", "Scripts", "python.exe")]
      : [
          join(BACKEND_ROOT, ".venv", "bin", "python"),
          join(BACKEND_ROOT, ".venv", "bin", "python3"),
        ];

  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  return process.platform === "win32" ? "python" : "python3";
}

export class EngineClient {
  private readonly child: ChildProcessWithoutNullStreams;
  private readonly reader: Interface;
  private readonly pending = new Map<string, Pending>();
  private readonly eventListeners = new Set<(event: EngineEvent) => void>();
  private counter = 0;
  private stderr = "";
  private dead: Error | null = null;

  /** The scratch directory used for this engine instance. */
  readonly root: string;
  readonly dataRoot: string;
  readonly configRoot: string;

  constructor() {
    this.root = mkdtempSync(join(tmpdir(), "vydrill-frontend-test-"));
    this.dataRoot = join(this.root, "data");
    this.configRoot = join(this.root, "config");

    this.child = spawn(
      findPython(),
      ["-m", "vydrill_engine"],
      {
        cwd: BACKEND_ROOT,
        env: {
          ...process.env,
          // These two variables redirect the engine's data and configuration
          // roots on **every** operating system. The XDG variables are only
          // honoured on Linux, so they are set as well for good measure.
          VYDRILL_DATA_ROOT: this.dataRoot,
          VYDRILL_CONFIG_ROOT: this.configRoot,
          XDG_DATA_HOME: this.dataRoot,
          XDG_CONFIG_HOME: this.configRoot,
          PYTHONUNBUFFERED: "1",
        },
        stdio: ["pipe", "pipe", "pipe"],
      },
    ) as ChildProcessWithoutNullStreams;

    this.reader = createInterface({ input: this.child.stdout });
    this.reader.on("line", (line) => this.onLine(line));
    this.child.stderr.on("data", (chunk: Buffer) => {
      this.stderr += chunk.toString();
    });

    // A dead engine must fail loudly instead of hanging the test.
    this.child.on("error", (error) => this.failAll(error));
    this.child.on("exit", (code, signal) => {
      if (code !== 0 && code !== null) {
        this.failAll(new Error(`the engine exited with code ${code} (signal ${signal})`));
      }
    });
  }

  /** Reject every in-flight request — the engine is gone. */
  private failAll(error: Error) {
    this.dead = error;
    for (const [, waiter] of this.pending) {
      waiter.reject(error);
    }
    this.pending.clear();
  }

  private onLine(line: string) {
    const text = line.trim();
    if (!text) return;

    let message: {
      type?: string;
      request_id?: string;
      ok?: boolean;
      payload?: unknown;
      error?: EngineError;
    };
    try {
      message = JSON.parse(text);
    } catch {
      return;
    }

    // Events are unsolicited; the response path only cares about replies.
    if (message.type !== "response") {
      if (message.type) {
        const event: EngineEvent = {
          type: message.type,
          payload: (message.payload as Record<string, unknown>) ?? {},
        };
        for (const listener of this.eventListeners) {
          try {
            listener(event);
          } catch {
            // A broken listener must never take the engine down.
          }
        }
      }
      return;
    }

    const waiter = this.pending.get(message.request_id ?? "");
    if (!waiter) return;
    this.pending.delete(message.request_id!);

    if (message.ok) {
      waiter.resolve({ ok: true, payload: message.payload });
    } else {
      waiter.resolve({
        ok: false,
        error: message.error ?? { code: "UNKNOWN", message: "unknown error", retryable: false },
      });
    }
  }

  /** Subscribe to the engine's unsolicited events. */
  onEvent(listener: (event: EngineEvent) => void): () => void {
    this.eventListeners.add(listener);
    return () => {
      this.eventListeners.delete(listener);
    };
  }

  /** Send a command and return the full response envelope. */
  async request<T = unknown>(
    type: string,
    payload: Record<string, unknown> = {},
  ): Promise<EngineResponse<T>> {
    if (this.dead) throw this.dead;

    this.counter += 1;
    const requestId = `t${this.counter}`;

    const reply = new Promise<EngineResponse<T>>((resolvePromise, rejectPromise) => {
      this.pending.set(requestId, {
        resolve: resolvePromise as (response: EngineResponse) => void,
        reject: rejectPromise,
      });
    });

    this.child.stdin.write(
      `${JSON.stringify({
        protocol_version: 1,
        request_id: requestId,
        type,
        payload,
      })}\n`,
    );

    return reply;
  }

  /** Send a command and await its payload. */
  async send<T = unknown>(type: string, payload: Record<string, unknown> = {}): Promise<T> {
    const response = await this.request<T>(type, payload);
    if (!response.ok) {
      const error = response.error!;
      throw new Error(`${error.code}: ${error.message}`);
    }
    return response.payload as T;
  }

  /** Wait until the engine answers a ping, proving it is ready for work. */
  async waitUntilReady(timeoutMs = 60_000): Promise<void> {
    const deadline = Date.now() + timeoutMs;
    let lastError: unknown = null;

    while (Date.now() < deadline) {
      if (this.dead) {
        throw new Error(`${this.dead.message}\n${this.stderr}`);
      }
      try {
        await this.send("ping");
        return;
      } catch (error) {
        lastError = error;
        await new Promise((r) => setTimeout(r, 200));
      }
    }
    throw new Error(
      `the engine did not become ready in ${timeoutMs}ms: ${String(lastError)}\n${this.stderr}`,
    );
  }

  /** The engine's log output, useful when a test fails. */
  logs(): string {
    return this.stderr;
  }

  async stop(): Promise<void> {
    this.reader.close();
    this.child.stdin.end();
    await new Promise<void>((resolvePromise) => {
      const timer = setTimeout(() => {
        this.child.kill("SIGKILL");
        resolvePromise();
      }, 5000);
      this.child.once("exit", () => {
        clearTimeout(timer);
        resolvePromise();
      });
    });
  }
}

// -- Bridge adapter ---------------------------------------------------------

/** A handle on the patched browser environment. */
export interface BridgeHarness {
  /** The engine the bridge forwards commands to. */
  readonly engine: EngineClient;
  /**
   * The error envelopes the bridge has forwarded, oldest first.
   *
   * The interface shows only the human-readable part of an error, so a test
   * that needs the machine-readable code — to tell a bot challenge apart
   * from a product fault — reads it from here.
   */
  readonly errors: EngineError[];
  /** Restore the environment (fetch, EventSource). */
  restore(): void;
}

/** Build a JSON response without depending on a particular fetch runtime. */
function jsonResponse(body: unknown, status = 200): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? "OK" : "Error",
    headers: {
      get: (name: string) =>
        name.toLowerCase() === "content-type" ? "application/json; charset=utf-8" : null,
    },
    async json() {
      return JSON.parse(text) as unknown;
    },
    async text() {
      return text;
    },
    clone() {
      return jsonResponse(body, status);
    },
  } as unknown as Response;
}

/** Resolve a request target against the loopback origin. */
function targetUrl(input: RequestInfo | URL): URL {
  if (typeof input === "string") return new URL(input, "http://127.0.0.1");
  if (input instanceof URL) return input;
  const anyInput = input as { url?: string; method?: string };
  return new URL(anyInput.url ?? "/", "http://127.0.0.1");
}

/**
 * Mount the bridge transport in front of a live engine.
 *
 * The patched `fetch` answers `/api/v1/health`, forwards
 * `POST /api/v1/<command>` to the engine and mirrors the bridge's error
 * envelope; the patched `EventSource` replays the engine's events to the
 * interface exactly as the server-sent-event stream would.
 */
export function mountBridge(engine: EngineClient): BridgeHarness {
  const scope = globalThis as unknown as Record<string, unknown>;
  const windowScope =
    typeof window === "undefined" ? null : (window as unknown as Record<string, unknown>);

  const previousFetch = scope.fetch;
  const previousEventSource = scope.EventSource;

  const streams = new Set<BridgeEventSource>();
  const errors: EngineError[] = [];

  const bridgeFetch = async (
    input: RequestInfo | URL,
    init?: RequestInit,
  ): Promise<Response> => {
    const url = targetUrl(input);
    const path = url.pathname;
    const method = (init?.method ?? "GET").toUpperCase();

    if (path === "/api/v1/health") {
      return jsonResponse({ ok: true, app: "VyDrill", version: "test" });
    }

    if (path === "/api/v1/events") {
      // The event stream is delivered through the EventSource stub.
      return jsonResponse({ ok: true });
    }

    if (!path.startsWith("/api/v1/")) {
      return jsonResponse(
        { error: { code: "BRIDGE_NOT_FOUND", message: "Unknown endpoint." } },
        404,
      );
    }

    const command = path.slice("/api/v1/".length);
    if (!command || command.includes("/")) {
      return jsonResponse(
        { error: { code: "BRIDGE_NOT_FOUND", message: "Unknown endpoint." } },
        404,
      );
    }

    let payload: Record<string, unknown> = {};
    if (typeof init?.body === "string" && init.body.trim()) {
      try {
        payload = JSON.parse(init.body) as Record<string, unknown>;
      } catch {
        return jsonResponse(
          { error: { code: "BRIDGE_INVALID_JSON", message: "The request body is not valid JSON." } },
          400,
        );
      }
    }

    if (method !== "POST") {
      return jsonResponse(
        { error: { code: "BRIDGE_NOT_FOUND", message: "Unknown endpoint." } },
        404,
      );
    }

    try {
      const response = await engine.request(command, payload);
      if (!response.ok) {
        // The real bridge answers HTTP 200 with an error envelope.
        if (response.error) errors.push(response.error);
        return jsonResponse({ ok: false, error: response.error });
      }
      return jsonResponse({ ok: true, payload: response.payload ?? {} });
    } catch (error) {
      const envelope: EngineError = {
        code: "BRIDGE_UNREACHABLE",
        message: error instanceof Error ? error.message : String(error),
        retryable: false,
      };
      errors.push(envelope);
      return jsonResponse({ ok: false, error: envelope });
    }
  };

  /** A stand-in for the browser's `EventSource`. */
  class BridgeEventSource {
    static readonly CONNECTING = 0;
    static readonly OPEN = 1;
    static readonly CLOSED = 2;

    readonly url: string;
    readyState = BridgeEventSource.OPEN;
    onmessage: ((event: MessageEvent) => void) | null = null;
    onerror: ((event: Event) => void) | null = null;
    onopen: ((event: Event) => void) | null = null;

    constructor(url: string | URL) {
      this.url = String(url);
      streams.add(this);
    }

    close() {
      this.readyState = BridgeEventSource.CLOSED;
      streams.delete(this);
    }

    addEventListener(): void {
      // The interface only uses the `onmessage` property.
    }

    removeEventListener(): void {
      // The interface only uses the `onmessage` property.
    }

    /** Push one engine event to the interface. */
    deliver(event: EngineEvent): void {
      const message = {
        data: JSON.stringify({ type: event.type, payload: event.payload }),
      } as MessageEvent;
      try {
        this.onmessage?.(message);
      } catch {
        // A broken listener must not break the stream.
      }
    }
  }

  scope.fetch = bridgeFetch;
  scope.EventSource = BridgeEventSource;
  if (windowScope) {
    windowScope.fetch = bridgeFetch;
    windowScope.EventSource = BridgeEventSource;
  }

  const unsubscribe = engine.onEvent((event) => {
    for (const stream of streams) {
      stream.deliver(event);
    }
  });

  return {
    engine,
    errors,
    restore() {
      unsubscribe();
      streams.clear();
      scope.fetch = previousFetch;
      scope.EventSource = previousEventSource;
      if (windowScope) {
        windowScope.fetch = previousFetch;
        windowScope.EventSource = previousEventSource;
      }
    },
  };
}
