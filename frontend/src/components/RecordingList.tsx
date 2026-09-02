import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { recordingThumbnailUrl } from "../api/mediaUrls";
import {
  flattenRecordings,
  useDeleteRecordings,
  useRecordings,
} from "../hooks/useRecordings";
import { Recording } from "../types";
import DateRangePicker from "./DateRangePicker";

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

  useEffect(() => {
    if (recordingsData) {
      setVisibleRecordings(fetchedRecordings);
    }
  }, [fetchedRecordings, recordingsData]);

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
    <button
      className={`filter-button ${hasActiveFilter ? "active" : ""}`}
      onClick={showFilterDrawer ? () => setShowFilterDrawer(false) : openDrawer}
      title="Filter recordings"
      aria-label={showFilterDrawer ? "Close recording filters" : "Filter recordings"}
      aria-expanded={showFilterDrawer}
    >
      <span className="filter-icon">&#x25BD;</span>
      {hasActiveFilter && <span className="filter-dot" />}
    </button>
  );

  const renderHeader = (actions?: ReactNode) => (
    <div className="recordings-header">
      <div className="recordings-header-lead">
        {filterButton}
        {refreshing && (
          <span className="recordings-refreshing">updating…</span>
        )}
      </div>
      <div className="recordings-header-actions">
        {actions}
      </div>
    </div>
  );

  const filterDrawer = (
    <div className={`filter-drawer-wrapper${showFilterDrawer ? " open" : ""}`}>
      <div className="filter-drawer">
        <div className="filter-drawer-body">
          <div className="filter-section">
            <h4>Subject</h4>
            <div className="subject-filter">
              <button
                className={`subject-filter-btn ${subjectFilter === "all" ? "active" : ""}`}
                onClick={() => setSubjectFilter("all")}
              >
                All
              </button>
              <button
                className={`subject-filter-btn ${subjectFilter === "human" ? "active" : ""}`}
                onClick={() => setSubjectFilter("human")}
              >
                👤 Humans
              </button>
              <button
                className={`subject-filter-btn ${subjectFilter === "cat" ? "active" : ""}`}
                onClick={() => setSubjectFilter("cat")}
              >
                🐱 Cats
              </button>
            </div>
          </div>
          <div className="filter-section">
            <h4>Date presets</h4>
            <div className="filter-presets">
              <button className="filter-preset" onClick={presetToday}>
                Today
              </button>
              <button className="filter-preset" onClick={presetYesterday}>
                Yesterday
              </button>
              <button className="filter-preset" onClick={presetLast7Days}>
                Last 7d
              </button>
              <button className="filter-preset" onClick={presetLast30Days}>
                Last 30d
              </button>
            </div>
          </div>
          <div className="filter-section">
            <h4>Custom range</h4>
            <DateRangePicker
              from={draftFrom}
              to={draftTo}
              onChange={(f, t) => {
                setDraftFrom(f);
                setDraftTo(t);
              }}
            />
            <div className="filter-drawer-actions">
              <button
                className="filter-modal-save"
                onClick={saveCustomRange}
                disabled={draftFrom === filterFrom && draftTo === filterTo}
              >
                Apply range
              </button>
            </div>
          </div>
          {hasDateFilter && (
            <button className="filter-clear" onClick={clearDateFilter}>
              Clear date filter
            </button>
          )}
        </div>
      </div>
    </div>
  );

  if (loading) {
    return (
      <div className="recordings">
        {renderHeader()}
        <div className="recordings-loading">Loading recordings...</div>
      </div>
    );
  }

  if (recordings.length === 0 && !loading) {
    if (hasActiveFilter) {
      return (
        <div className="recordings">
          {renderHeader()}
          {filterDrawer}
          <div className="recordings-empty">
            No recordings match this filter.
          </div>
        </div>
      );
    }
    return (
      <div className="recordings">
        {renderHeader()}
        <div className="recordings-empty">
          No recordings yet. Motion-triggered recordings will appear here.
        </div>
      </div>
    );
  }

  return (
    <div className="recordings">
      {renderHeader(
        <>
          {editing && selected.size > 0 && (
            <button
              className="delete-button"
              onClick={deleteSelected}
              disabled={deleting}
            >
              {deleting ? "Deleting..." : `Delete (${selected.size})`}
            </button>
          )}
          <button
            className={`edit-button ${editing ? "active" : ""}`}
            onClick={toggleEditing}
          >
            {editing ? "Done" : "Edit"}
          </button>
        </>,
      )}
      {filterDrawer}
      {editing && recordings.length > 1 && (
        <button className="select-all-button" onClick={selectAll}>
          {recordings.every((r) => selected.has(r.id))
            ? "Deselect all"
            : "Select all"}
        </button>
      )}
      <ul className="recording-list">
        {recordings.map((rec) => (
          <li
            key={rec.id}
            className={`recording-item ${editing && selected.has(rec.id) ? "selected" : ""}`}
          >
            {editing && (
              <label
                className="recording-checkbox"
                onClick={(e) => e.stopPropagation()}
              >
                <input
                  type="checkbox"
                  checked={selected.has(rec.id)}
                  onChange={() => toggleSelect(rec.id)}
                />
              </label>
            )}
            <button onClick={() => onSelect(rec)} className="recording-button">
              {rec.has_thumbnail ? (
                <img
                  className="recording-thumbnail"
                  src={recordingThumbnailUrl(baseUrl, rec.id, rec.analyzed)}
                  alt=""
                  // The list pages in 20 at a time and grows as you scroll;
                  // without this every thumbnail of every page is fetched the
                  // moment it is added to the DOM, on screen or not. The
                  // intrinsic size matches .recording-thumbnail so lazy rows
                  // still reserve their space and nothing reflows on load.
                  loading="lazy"
                  decoding="async"
                  width={80}
                  height={60}
                />
              ) : (
                <span className="recording-icon">📹</span>
              )}
              <span className="recording-info">
                <span className="recording-time">
                  {formatTimestamp(rec.timestamp)}
                </span>
                <span className="recording-meta">
                  {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
                </span>
                {(rec.has_human || rec.has_cat) && (
                  <span className="recording-badges">
                    {rec.has_human && (
                      <span className="badge badge-human">
                        <img src="/human.jpeg" alt="" className="badge-icon" />
                        Human
                      </span>
                    )}
                    {rec.has_cat && (
                      <span className="badge badge-cat">
                        <img src="/cat.jpeg" alt="" className="badge-icon" />
                        Cat
                      </span>
                    )}
                  </span>
                )}
              </span>
              <span className="recording-play">▶</span>
            </button>
          </li>
        ))}
      </ul>
      {loadingMore && <div className="recordings-loading">Loading more...</div>}
      <div ref={sentinelRef} style={{ height: 1 }} />
    </div>
  );
}

export default RecordingList;
