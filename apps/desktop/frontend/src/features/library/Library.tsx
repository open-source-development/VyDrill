/**
 * The Media Library screen (architecture §7.3).
 *
 * A searchable index of everything VyDrill has produced. Deleting an entry
 * removes it from VyDrill — the index row and the output row — and leaves
 * the downloaded file exactly where it is, because the file belongs to the
 * user.
 */

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, FolderOpen, Library as LibraryIcon, Search, Trash2 } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  Input,
  Skeleton,
} from "@/components/ui";
import { api } from "@/services/ipc";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { LibraryItem } from "@/types";

export function LibraryScreen() {
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const search = useCallback(async (term: string) => {
    setLoading(true);
    try {
      const result = await api.searchLibrary(term);
      setItems(result.items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void search(query), 250);
    return () => window.clearTimeout(timer);
  }, [query, search]);

  const reveal = async (path: string) => {
    try {
      const result = await api.reveal(path);
      if (!result.ok) {
        setNotice("This system could not open the file manager.");
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    }
  };

  const removeRecord = async (item: LibraryItem) => {
    if (settingsConfirm()) {
      await api.removeFromLibrary(item.id);
      setNotice(`Removed "${item.title}" from the library index. The file was not deleted.`);
      void search(query);
    }
  };

  /**
   * Delete the entry from VyDrill, keeping the downloaded file.
   *
   * The video is the user's: it stays on the disk, where the download folder
   * put it. Only VyDrill's own records — the index row and the output row —
   * are removed, so the file is no longer tracked by the application.
   */
  const deleteEntry = async (item: LibraryItem) => {
    const confirmed = window.confirm(
      `Remove "${item.title}" from VyDrill?\n\n` +
        `${item.path}\n\n` +
        "The downloaded file is kept on the disk. Only VyDrill's records are removed.",
    );
    if (!confirmed) return;

    try {
      const result = await api.deleteLibraryEntry(item.id);
      if (!result.ok) {
        setNotice(`Could not remove the entry: ${result.error ?? "unknown error"}`);
      } else {
        setNotice(`Removed "${item.title}" from VyDrill. The file was kept on the disk.`);
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      void search(query);
    }
  };

  const settingsConfirm = () =>
    typeof window === "undefined" || window.confirm
      ? window.confirm(
          "Remove this item from the library index?\n\nThe file on disk will NOT be deleted.",
        )
      : true;

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-4 sm:p-6">
      <Card>
        <CardBody>
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted"
              aria-hidden
            />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search your library by title or path…"
              className="pl-9"
              aria-label="Search library"
            />
          </div>
        </CardBody>
      </Card>

      {notice ? (
        <Alert tone="info" icon={<AlertTriangle className="size-4" />}>
          {notice}
        </Alert>
      ) : null}
      {error ? <Alert tone="error">{error}</Alert> : null}

      <Card>
        <CardBody className="p-0">
          {loading ? (
            <div className="space-y-2 p-4">
              <Skeleton className="h-14 w-full" />
              <Skeleton className="h-14 w-full" />
              <Skeleton className="h-14 w-full" />
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={<LibraryIcon className="size-5" aria-hidden />}
              title={query ? "No matching items" : "Your library is empty"}
              description={
                query
                  ? "Try a different search term."
                  : "Completed downloads and conversions are indexed here automatically."
              }
            />
          ) : (
            <ul className="divide-y divide-border">
              {items.map((item) => (
                <li key={item.id} className="flex items-center gap-3 px-4 py-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="truncate text-sm font-medium">{item.title}</p>
                      {item.missing ? (
                        <Badge tone="warning">
                          <AlertTriangle className="size-3" aria-hidden /> Missing
                        </Badge>
                      ) : null}
                    </div>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-muted" title={item.path}>
                      {item.path}
                    </p>
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-muted">
                      {item.container ? <span>{item.container.toUpperCase()}</span> : null}
                      {item.video_codec ? <span>{item.video_codec}</span> : null}
                      {item.audio_codec ? <span>{item.audio_codec}</span> : null}
                      <span>{formatBytes(item.size_bytes)}</span>
                      <span>{formatDateTime(item.verified_at)}</span>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Reveal in file manager"
                      onClick={() => void reveal(item.path)}
                    >
                      <FolderOpen className="size-4" aria-hidden />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Remove from the library index (the file is kept)"
                      onClick={() => void removeRecord(item)}
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      title="Remove this entry from VyDrill — the downloaded file is kept on the disk"
                      onClick={() => void deleteEntry(item)}
                    >
                      Delete
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
