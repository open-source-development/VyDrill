/**
 * Integrated source search for the Stream screen.
 *
 * Search is a discovery layer only: it finds candidate videos without
 * changing the player, the active stream or any of the playback settings.
 * Choosing a result hands its address back to the Stream screen, which runs
 * the ordinary Inspect flow and discovers the item afresh before playback.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, RotateCcw, Search } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Input,
  Label,
  cn,
} from "@/components/ui";
import { DurationChip } from "@/components/JobBits";
import { api } from "@/services/ipc";
import type { SourceSearchResult } from "@/types";

/** The number of candidates one search asks the engine for. */
/** How many results one search asks the source for. YouTube offers pages of
 * matches for every query; ten made the list feel truncated next to the
 * site itself, so the list carries a fuller page. */
const SEARCH_LIMIT = 20;

/** The longest query accepted by the engine. */
const MAX_SEARCH_QUERY_LENGTH = 500;

/** A search that has not answered within this time is reported as failed. */
const SEARCH_TIMEOUT_MS = 30_000;

/** Wait for one operation, but never longer than the stated deadline. */
function withTimeout<T>(operation: Promise<T>, milliseconds: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error(message)), milliseconds);
    operation.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        window.clearTimeout(timer);
        reject(error);
      },
    );
  });
}

export interface SourceSearchProps {
  /** Called when the user chooses a result. It does not start playback. */
  onSelect: (result: SourceSearchResult) => void | Promise<void>;
  /** Whether remote result artwork may be shown. */
  showThumbnails?: boolean;
}

export function SourceSearch({ onSelect, showThumbnails = true }: SourceSearchProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SourceSearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);
  const [selecting, setSelecting] = useState<string | null>(null);
  /** The result chosen for inspection, shown as a compact summary. */
  const [selected, setSelected] = useState<SourceSearchResult | null>(null);
  /** The list kept while the compact selection summary is showing. */
  const [previousResults, setPreviousResults] = useState<SourceSearchResult[]>([]);

  /** The newest search request. An older answer is ignored when it arrives. */
  const requestRef = useRef(0);
  /** The query of the latest submitted search, used by the retry action. */
  const lastQueryRef = useRef("");

  useEffect(() => {
    return () => {
      requestRef.current += 1;
    };
  }, []);

  const runSearch = useCallback(async (value: string) => {
    const cleanQuery = value.trim().slice(0, MAX_SEARCH_QUERY_LENGTH);
    if (!cleanQuery) {
      setError("Enter something to search for.");
      setResults([]);
      setSearched(false);
      return;
    }

    lastQueryRef.current = cleanQuery;
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    setResults([]);
    setSelected(null);
    setPreviousResults([]);
    setSearched(true);

    try {
      const response = await withTimeout(
        api.searchSources(cleanQuery, SEARCH_LIMIT),
        SEARCH_TIMEOUT_MS,
        "The search took too long. Check the connection and try again.",
      );
      if (requestId !== requestRef.current) return;
      setResults(response.results);
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, []);

  const choose = useCallback(
    async (result: SourceSearchResult) => {
      if (!result.available || selecting) return;
      setSelecting(result.source_key);
      setError(null);

      // Collapse the long result list before the inspection starts. On a
      // phone, leaving it open pushes the inspected player far below the
      // fold and makes a successful search look as if it is still loading.
      setPreviousResults(results);
      setSelected(result);
      setResults([]);
      setSearched(false);

      try {
        await onSelect(result);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setSelecting(null);
      }
    },
    [onSelect, results, selecting],
  );

  const showEmpty = searched && !loading && !error && results.length === 0;

  if (selected) {
    return (
      <Card>
        <CardBody className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="text-xs font-semibold text-text">Selected video</p>
            <p className="mt-0.5 truncate text-xs text-muted">{selected.title}</p>
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={selecting !== null}
            onClick={() => {
              setSelected(null);
              setResults(previousResults);
              setSearched(true);
              setError(null);
            }}
            icon={
              selecting ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
              ) : (
                <RotateCcw className="size-3.5" aria-hidden />
              )
            }
          >
            {selecting ? "Inspecting…" : "Choose another"}
          </Button>
        </CardBody>
        {error ? (
          <div className="px-4 pb-4 sm:px-5">
            <Alert
              tone="error"
              title="The video could not be inspected"
              icon={<AlertTriangle className="size-4" />}
            >
              {error}
            </Alert>
          </div>
        ) : null}
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader
        title="Search YouTube"
        description="Find a video by title, channel or topic, then inspect it in VyDrill's own player."
      />
      <CardBody className="space-y-4">
        <form
          className="flex items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void runSearch(query);
          }}
        >
          <div className="min-w-0 flex-1">
            <Label htmlFor="source-search-query">Search YouTube</Label>
            <Input
              id="source-search-query"
              type="search"
              value={query}
              onChange={(event) =>
                setQuery(event.currentTarget.value.slice(0, MAX_SEARCH_QUERY_LENGTH))
              }
              placeholder="Title, channel or topic…"
              autoComplete="off"
              spellCheck={false}
              maxLength={MAX_SEARCH_QUERY_LENGTH}
              aria-label="Search YouTube"
            />
          </div>
          <Button
            type="submit"
            disabled={!query.trim()}
            aria-busy={loading}
            icon={<Search className="size-4" aria-hidden />}
          >
            Search
          </Button>
        </form>

        {loading ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 text-xs text-muted"
          >
            <Loader2 className="size-4 animate-spin" aria-hidden />
            Searching YouTube…
          </div>
        ) : null}

        {error ? (
          <Alert tone="error" title="Search failed" icon={<AlertTriangle className="size-4" />}>
            <div className="space-y-2">
              <p>{error}</p>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void runSearch(lastQueryRef.current)}
                icon={<RotateCcw className="size-3.5" aria-hidden />}
              >
                Try again
              </Button>
            </div>
          </Alert>
        ) : null}

        {showEmpty ? (
          <EmptyState
            icon={<Search className="size-5" aria-hidden />}
            title="No videos found"
            description="Try a different title, channel or topic."
            className="py-6"
          />
        ) : null}

        {results.length > 0 ? (
          <ul
            aria-label="YouTube search results"
            aria-busy={loading}
            className="max-h-72 divide-y divide-border overflow-y-auto overscroll-contain"
          >
            {results.map((result) => (
              <li key={result.source_key}>
                <button
                  type="button"
                  disabled={!result.available || selecting !== null}
                  onClick={() => void choose(result)}
                  aria-label={`Inspect ${result.title}`}
                  className={cn(
                    "flex w-full items-center gap-3 px-1 py-2.5 text-left transition-colors",
                    result.available
                      ? "hover:bg-surface-sunken/60"
                      : "cursor-not-allowed opacity-60",
                  )}
                >
                  {result.thumbnail && showThumbnails ? (
                    <img
                      src={result.thumbnail}
                      alt=""
                      className="h-12 w-20 shrink-0 rounded-md object-cover"
                      onError={(event) => {
                        event.currentTarget.style.display = "none";
                      }}
                    />
                  ) : null}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-semibold text-text">
                      {result.title}
                    </span>
                    <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted">
                      {result.creator ? <span className="truncate">{result.creator}</span> : null}
                      <DurationChip seconds={result.duration} />
                      {result.live_status && result.live_status !== "not_live" ? (
                        <Badge tone="info">{result.live_status.replaceAll("_", " ")}</Badge>
                      ) : null}
                      {!result.available ? <Badge tone="warning">unavailable</Badge> : null}
                    </span>
                  </span>
                  {selecting === result.source_key ? (
                    <Loader2 className="size-4 shrink-0 animate-spin text-muted" aria-hidden />
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </CardBody>
    </Card>
  );
}
