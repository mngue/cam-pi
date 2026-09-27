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
} from "../hooks/useRecordings";
import { Recording } from "../types";
import { SubjectBadge } from "./SubjectBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

// The calendar pulls in react-day-picker and date-fns (~70 KB minified) and
// only appears once the filter drawer is opened, so keep it out of the
// initial bundle the Pi has to serve on every page load.
const DateRangePicker = lazy(() => import("./DateRangePicker"));

interface Props {
  onSelect: (recording: Recording) => void;
  baseUrl?: string;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTimeAgo(timestamp: string): string {
  const date = new Date(timestamp.replace(" ", "T"));
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${Math.floor(diffHours / 24)}d ago`;
}

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp.replace(" ", "T"));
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

function RecordingList({ onSelect, baseUrl = "" }: Props) {
  const [visibleRecordings, setVisibleRecordings] = useState<Recording[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);
  const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set());
  const [deleteRefreshing, setDeleteRefreshing] = useState(false);
  const [filterFrom, setFilterFrom] = useState("");
  const [filterTo, setFilterTo] = useState("");
  const [showFilterDrawer, setShowFilterDrawer] = useState(false);
  const [subjectFilter, setSubjectFilter] = useState<"all" | "human" | "cat">(
    "all",
  );
  const [draftFrom, setDraftFrom] = useState("");
  const [draftTo, setDraftTo] = useState("");
  const sentinelRef = useRef<HTMLDivElement>(null);
  const apiFilters = useMemo(
    () => ({
      limit: 20,
      after: filterFrom ? filterFrom.replace("T", " ") : undefined,
      before: filterTo ? filterTo.replace("T", " ") : undefined,
      subject: subjectFilter === "all" ? undefined : subjectFilter,
    }),
    [filterFrom, filterTo, subjectFilter],
  );
  const recordingsQuery = useRecordings(baseUrl, apiFilters);
  const deleteMutation = useDeleteRecordings(baseUrl, apiFilters);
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
    () => baseRecordings.filter((recording) => !deletingIds.has(recording.id)),
    [baseRecordings, deletingIds],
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
    const allSelected = recordings.every((r) => selected.has(r.id));
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) {
        recordings.forEach((r) => next.delete(r.id));
      } else {
        recordings.forEach((r) => next.add(r.id));
      }
      return next;
    });
  };

  const toggleEditing = () => {
    if (editing) setSelected(new Set());
    setEditing((prev) => !prev);
  };

  const deleteSelected = async () => {
    if (selected.size === 0) return;
    const ids = Array.from(selected);
    setDeletingIds(new Set(ids));
    try {
      await deleteMutation.mutateAsync(ids);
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
            <h4 className={sectionTitle}>Subject</h4>
            <ToggleGroup
              type="single"
              variant="outline"
              value={subjectFilter}
              onValueChange={(value) =>
                value && setSubjectFilter(value as "all" | "human" | "cat")
              }
            >
              <ToggleGroupItem value="all">All</ToggleGroupItem>
              <ToggleGroupItem value="human">Humans</ToggleGroupItem>
              <ToggleGroupItem value="cat">Cats</ToggleGroupItem>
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
          {editing && selected.size > 0 && (
            <Button
              variant="destructive"
              size="sm"
              onClick={deleteSelected}
              disabled={deleting}
            >
              {deleting ? "Deleting..." : `Delete (${selected.size})`}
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
      {editing && recordings.length > 1 && (
        <Button variant="ghost" size="sm" className="mb-2" onClick={selectAll}>
          {recordings.every((r) => selected.has(r.id))
            ? "Deselect all"
            : "Select all"}
        </Button>
      )}
      <ul className="space-y-1">
        {recordings.map((rec) => (
          <li
            key={rec.id}
            className={cn(
              "flex items-center gap-2 rounded-lg border border-transparent",
              editing &&
                selected.has(rec.id) &&
                "border-destructive/60 bg-destructive/10",
            )}
          >
            {editing && (
              <Checkbox
                className="ml-2"
                checked={selected.has(rec.id)}
                onCheckedChange={() => toggleSelect(rec.id)}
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
                  src={recordingThumbnailUrl(baseUrl, rec.id, rec.analyzed)}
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
          </li>
        ))}
      </ul>
      {loadingMore && <RowSkeletons count={2} />}
      <div ref={sentinelRef} style={{ height: 1 }} />
    </div>
  );
}

export default RecordingList;
