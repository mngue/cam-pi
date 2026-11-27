import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import { ListFilter, Play, Video } from "lucide-react";
import { recordingThumbnailUrl } from "../api/mediaUrls";
import {
  flattenRecordings,
  useDeleteRecordings,
  useRecordings,
  useSetRecordingSaved,
} from "../hooks/useRecordings";
import { Recording } from "../types";
import { SaveToggle } from "./SaveToggle";
import { SubjectBadge } from "./SubjectBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { formatTimeAgo, parseTimestamp } from "@/lib/format";
import { cn } from "@/lib/utils";

// The calendar pulls in react-day-picker and date-fns (~70 KB minified) and
// only appears once the filter drawer is opened, so keep it out of the
// initial bundle the Pi has to serve on every page load.
const DateRangePicker = lazy(() => import("./DateRangePicker"));

type SubjectFilter = "all" | "human" | "cat" | "saved";

interface Props {
  onSelect: (recording: Recording) => void;
  baseUrl?: string;
  // The all-cameras feed: rows carry camera_name, and the thumbnail lives
  // under that camera's own prefix rather than baseUrl.
  cameraUrlFor?: (recording: Recording) => string;
}

// Ids are unique per camera only, so the feed keys rows by camera too.
function rowKey(recording: Recording): string {
  return recording.camera_id
    ? `${recording.camera_id}/${recording.id}`
    : recording.id;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTimestamp(timestamp: string): string {
  const date = parseTimestamp(timestamp);
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function toDatetimeLocal(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function RowSkeletons({ count = 3 }: { count?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-3 p-2">
          <Skeleton className="h-[60px] w-20 rounded-md" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-3 w-24" />
          </div>
        </div>
      ))}
    </div>
  );
}

function RecordingList({ onSelect, baseUrl = "", cameraUrlFor }: Props) {
  const [visibleRecordings, setVisibleRecordings] = useState<Recording[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);
  const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set());
  const [deleteRefreshing, setDeleteRefreshing] = useState(false);
  const [filterFrom, setFilterFrom] = useState("");
  const [filterTo, setFilterTo] = useState("");
  const [showFilterDrawer, setShowFilterDrawer] = useState(false);
  const [subjectFilter, setSubjectFilter] = useState<SubjectFilter>("all");
  const [draftFrom, setDraftFrom] = useState("");
  const [draftTo, setDraftTo] = useState("");
  const sentinelRef = useRef<HTMLDivElement>(null);
  const apiFilters = useMemo(
    () => ({
      limit: 20,
      // The bounds are browser-local wall time; send them as instants so the
      // backend can convert to the Pi's zone.
      after: filterFrom ? new Date(filterFrom).toISOString() : undefined,
      before: filterTo ? new Date(filterTo).toISOString() : undefined,
      subject:
        subjectFilter === "human" || subjectFilter === "cat"
          ? subjectFilter
          : undefined,
      saved: subjectFilter === "saved" ? true : undefined,
    }),
    [filterFrom, filterTo, subjectFilter],
  );
  const recordingsQuery = useRecordings(baseUrl, apiFilters);
  const deleteMutation = useDeleteRecordings(baseUrl, apiFilters);
  const saveMutation = useSetRecordingSaved(baseUrl);
  const {
    data: recordingsData,
    fetchNextPage,
    hasNextPage,
    isFetching,
    isFetchingNextPage,
    isLoading,
    refetch: refreshRecordings,
  } = recordingsQuery;
  const fetchedRecordings = useMemo(
    () => flattenRecordings(recordingsData?.pages),
    [recordingsData?.pages],
  );
  const baseRecordings = recordingsData ? fetchedRecordings : visibleRecordings;
  const recordings = useMemo(
    () =>
      baseRecordings.filter((recording) => !deletingIds.has(rowKey(recording))),
    [baseRecordings, deletingIds],
  );
  // Saved recordings are protected from deletion, so they cannot be selected.
  const selectable = useMemo(
    () => recordings.filter((recording) => !recording.saved),
    [recordings],
  );
  const selectedRows = useMemo(
    () => selectable.filter((recording) => selected.has(rowKey(recording))),
    [selectable, selected],
  );
  const loading = recordings.length === 0 && isLoading;
  const loadingMore = isFetchingNextPage;
  const hasMore = hasNextPage;
  const refreshing =
    recordings.length > 0 && isFetching && !isLoading && !isFetchingNextPage;
  const deleting = deleteMutation.isPending || deleteRefreshing;

  // Remember the last fetched list so a filter change keeps showing it
  // while the new query loads.
  if (recordingsData && visibleRecordings !== fetchedRecordings) {
    setVisibleRecordings(fetchedRecordings);
  }

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && hasMore && !loadingMore) {
          fetchNextPage();
        }
      },
      { threshold: 0.1 },
    );

    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [fetchNextPage, hasMore, loadingMore]);

  const toggleSelect = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectAll = () => {
    const allSelected = selectable.every((r) => selected.has(rowKey(r)));
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) {
        selectable.forEach((r) => next.delete(rowKey(r)));
      } else {
        selectable.forEach((r) => next.add(rowKey(r)));
      }
      return next;
    });
  };

  const toggleEditing = () => {
    if (editing) setSelected(new Set());
    setEditing((prev) => !prev);
  };

  const deleteSelected = async () => {
    if (selectedRows.length === 0) return;
    // One request per camera: in the feed each row deletes under its own
    // camera's prefix.
    const batches = new Map<string, string[]>();
    for (const rec of selectedRows) {
      const url = cameraUrlFor?.(rec) ?? baseUrl;
      batches.set(url, [...(batches.get(url) ?? []), rec.id]);
    }
    setDeletingIds(new Set(selectedRows.map(rowKey)));
    try {
      await deleteMutation.mutateAsync(
        [...batches].map(([url, ids]) => ({ baseUrl: url, ids })),
      );
      setDeleteRefreshing(true);
      await refreshRecordings();
      setSelected(new Set());
      setEditing(false);
    } catch (err) {
      console.error("Failed to delete recordings:", err);
    } finally {
      setDeleteRefreshing(false);
      setDeletingIds(new Set());
    }
  };

  const applyFilter = useCallback((from: string, to: string) => {
    setFilterFrom(from);
    setFilterTo(to);
  }, []);

  const applyPreset = (from: string, to: string) => {
    applyFilter(from, to);
    setShowFilterDrawer(false);
  };

  const presetToday = () => {
    const now = new Date();
    applyPreset(
      toDatetimeLocal(
        new Date(now.getFullYear(), now.getMonth(), now.getDate()),
      ),
      "",
    );
  };

  const presetYesterday = () => {
    const now = new Date();
    applyPreset(
      toDatetimeLocal(
        new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1),
      ),
      toDatetimeLocal(
        new Date(now.getFullYear(), now.getMonth(), now.getDate()),
      ),
    );
  };

  const presetLast7Days = () => {
    const now = new Date();
    applyPreset(
      toDatetimeLocal(
        new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7),
      ),
      "",
    );
  };

  const presetLast30Days = () => {
    const now = new Date();
    applyPreset(
      toDatetimeLocal(
        new Date(now.getFullYear(), now.getMonth(), now.getDate() - 30),
      ),
      "",
    );
  };

  const saveCustomRange = () => {
    applyFilter(draftFrom, draftTo);
  };

  const clearDateFilter = () => {
    applyFilter("", "");
    setDraftFrom("");
    setDraftTo("");
  };

  const hasDateFilter = !!(filterFrom || filterTo);
  const hasActiveFilter = hasDateFilter || subjectFilter !== "all";

  const openDrawer = () => {
    setDraftFrom(filterFrom);
    setDraftTo(filterTo);
    setShowFilterDrawer(true);
  };

  const filterButton = (
    <Button
      variant="outline"
      size="icon"
      className="relative"
      onClick={showFilterDrawer ? () => setShowFilterDrawer(false) : openDrawer}
      title="Filter recordings"
      aria-label={
        showFilterDrawer ? "Close recording filters" : "Filter recordings"
      }
      aria-expanded={showFilterDrawer}
    >
      <ListFilter />
      {hasActiveFilter && (
        <span className="absolute top-1 right-1 size-2 rounded-full bg-primary" />
      )}
    </Button>
  );

  const renderHeader = (actions?: ReactNode) => (
    <div className="mb-3 flex items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        {filterButton}
        {refreshing && (
          <span className="text-xs text-muted-foreground">updating…</span>
        )}
      </div>
      <div className="flex items-center gap-2">{actions}</div>
    </div>
  );

  const sectionTitle =
    "mb-2 text-xs font-medium tracking-wider text-muted-foreground uppercase";

  // No CollapsibleTrigger: the filter button keeps openDrawer, which copies
  // the applied filter into the drafts before opening.
  const filterDrawer = (
    <Collapsible open={showFilterDrawer} onOpenChange={setShowFilterDrawer}>
      <CollapsibleContent>
        <div className="mb-4 space-y-4 rounded-lg border p-4">
          <div>
            <h4 className={sectionTitle}>Show</h4>
            <ToggleGroup
              type="single"
              variant="outline"
              value={subjectFilter}
              onValueChange={(value) =>
                value && setSubjectFilter(value as SubjectFilter)
              }
            >
              <ToggleGroupItem value="all">All</ToggleGroupItem>
              <ToggleGroupItem value="human">Humans</ToggleGroupItem>
              <ToggleGroupItem value="cat">Cats</ToggleGroupItem>
              <ToggleGroupItem value="saved">Saved</ToggleGroupItem>
            </ToggleGroup>
          </div>
          <div>
            <h4 className={sectionTitle}>Date presets</h4>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={presetToday}>
                Today
              </Button>
              <Button variant="outline" size="sm" onClick={presetYesterday}>
                Yesterday
              </Button>
              <Button variant="outline" size="sm" onClick={presetLast7Days}>
                Last 7d
              </Button>
              <Button variant="outline" size="sm" onClick={presetLast30Days}>
                Last 30d
              </Button>
            </div>
          </div>
          <div>
            <h4 className={sectionTitle}>Custom range</h4>
            {showFilterDrawer && (
              <Suspense
                fallback={<Skeleton className="h-80 w-72 rounded-md" />}
              >
                <DateRangePicker
                  from={draftFrom}
                  to={draftTo}
                  onChange={(f, t) => {
                    setDraftFrom(f);
                    setDraftTo(t);
                  }}
                />
              </Suspense>
            )}
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={saveCustomRange}
                disabled={draftFrom === filterFrom && draftTo === filterTo}
              >
                Apply range
              </Button>
              {hasDateFilter && (
                <Button variant="ghost" size="sm" onClick={clearDateFilter}>
                  Clear date filter
                </Button>
              )}
            </div>
          </div>
        </div>
      </CollapsibleContent>
    </Collapsible>
  );

  const emptyText = "py-10 text-center text-sm text-muted-foreground";

  if (loading) {
    return (
      <div>
        {renderHeader()}
        <RowSkeletons />
      </div>
    );
  }

  if (recordings.length === 0 && !loading) {
    if (hasActiveFilter) {
      return (
        <div>
          {renderHeader()}
          {filterDrawer}
          <p className={emptyText}>No recordings match this filter.</p>
        </div>
      );
    }
    return (
      <div>
        {renderHeader()}
        <p className={emptyText}>
          No recordings yet. Motion-triggered recordings will appear here.
        </p>
      </div>
    );
  }

  return (
    <div>
      {renderHeader(
        <>
          {editing && selectedRows.length > 0 && (
            <Button
              variant="destructive"
              size="sm"
              onClick={deleteSelected}
              disabled={deleting}
            >
              {deleting ? "Deleting..." : `Delete (${selectedRows.length})`}
            </Button>
          )}
          <Button
            variant={editing ? "secondary" : "outline"}
            size="sm"
            onClick={toggleEditing}
          >
            {editing ? "Done" : "Edit"}
          </Button>
        </>,
      )}
      {filterDrawer}
      {editing && selectable.length > 1 && (
        <Button variant="ghost" size="sm" className="mb-2" onClick={selectAll}>
          {selectable.every((r) => selected.has(rowKey(r)))
            ? "Deselect all"
            : "Select all"}
        </Button>
      )}
      <ul className="space-y-1">
        {recordings.map((rec) => (
          <li
            key={rowKey(rec)}
            className={cn(
              "flex items-center gap-2 rounded-lg border border-transparent",
              editing &&
                selected.has(rowKey(rec)) &&
                !rec.saved &&
                "border-destructive/60 bg-destructive/10",
            )}
          >
            {editing && (
              <Checkbox
                className="ml-2"
                checked={selected.has(rowKey(rec)) && !rec.saved}
                disabled={rec.saved}
                onCheckedChange={() => toggleSelect(rowKey(rec))}
                aria-label={`Select recording ${formatTimestamp(rec.timestamp)}`}
              />
            )}
            <button
              onClick={() => onSelect(rec)}
              className="flex min-w-0 flex-1 items-center gap-3 rounded-lg p-2 text-left transition-colors outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
            >
              {rec.has_thumbnail ? (
                <img
                  className="h-[60px] w-20 shrink-0 rounded-md border object-cover"
                  src={recordingThumbnailUrl(
                    cameraUrlFor?.(rec) ?? baseUrl,
                    rec.id,
                    rec.analyzed,
                  )}
                  alt=""
                  // The list pages in 20 at a time and grows as you scroll;
                  // without this every thumbnail of every page is fetched the
                  // moment it is added to the DOM, on screen or not. The
                  // intrinsic size matches the h-[60px] w-20 box so lazy rows
                  // still reserve their space and nothing reflows on load.
                  loading="lazy"
                  decoding="async"
                  width={80}
                  height={60}
                />
              ) : (
                <span className="flex h-[60px] w-20 shrink-0 items-center justify-center rounded-md border bg-muted">
                  <Video className="size-5 text-muted-foreground" />
                </span>
              )}
              <span className="flex min-w-0 flex-1 flex-col gap-1">
                <span className="text-sm font-medium">
                  {formatTimestamp(rec.timestamp)}
                  {cameraUrlFor && rec.camera_name && (
                    <span className="ml-2 font-normal text-muted-foreground">
                      {rec.camera_name}
                    </span>
                  )}
                </span>
                <span className="text-xs text-muted-foreground">
                  {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
                </span>
                {(rec.has_human || rec.has_cat) && (
                  <span className="flex gap-1">
                    {rec.has_human && <SubjectBadge subject="human" />}
                    {rec.has_cat && <SubjectBadge subject="cat" />}
                  </span>
                )}
              </span>
              <Play className="size-4 shrink-0 text-muted-foreground" />
            </button>
            <SaveToggle
              saved={rec.saved}
              onToggle={(saved) =>
                saveMutation.mutate({
                  id: rec.id,
                  saved,
                  // A feed row saves under its own camera's prefix.
                  baseUrl: cameraUrlFor?.(rec),
                })
              }
              className="mr-1 shrink-0"
            />
          </li>
        ))}
      </ul>
      {loadingMore && <RowSkeletons count={2} />}
      <div ref={sentinelRef} style={{ height: 1 }} />
    </div>
  );
}

export default RecordingList;
