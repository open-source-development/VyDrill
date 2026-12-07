declare module "whatwg-fetch";

declare module "abort-controller" {
  export class AbortSignal extends EventTarget {
    readonly aborted: boolean;
    readonly reason: unknown;
    onabort: ((this: AbortSignal, event: Event) => unknown) | null;
    throwIfAborted(): void;
  }

  export class AbortController {
    readonly signal: AbortSignal;
    abort(reason?: unknown): void;
  }
}

declare module "url-search-params-polyfill" {
  export class URLSearchParams {
    constructor(init?: string | string[][] | Record<string, string> | URLSearchParams);
    append(name: string, value: string): void;
    delete(name: string): void;
    get(name: string): string | null;
    getAll(name: string): string[];
    has(name: string): boolean;
    set(name: string, value: string): void;
    sort(): void;
    toString(): string;
    forEach(
      callback: (value: string, key: string, parent: URLSearchParams) => void,
      thisArg?: unknown,
    ): void;
    [Symbol.iterator](): IterableIterator<[string, string]>;
  }
}
