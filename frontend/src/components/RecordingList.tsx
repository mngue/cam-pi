import { useCallback, useEffect, useRef, useState } from "react";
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
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [filterFrom, setFilterFrom] = useState("");
  const [filterTo, setFilterTo] = useState("");
  const [showFilterDrawer, setShowFilterDrawer] = useState(false);
  const [subjectFilter, setSubjectFilter] = useState<'all' | 'human' | 'cat'>('all');
  const [draftFrom, setDraftFrom] = useState("");
  const [draftTo, setDraftTo] = useState("");
  const filterFromRef = useRef("");
  const filterToRef = useRef("");
  const subjectFilterRef = useRef<'all' | 'human' | 'cat'>('all');
  filterFromRef.current = filterFrom;
  filterToRef.current = filterTo;
  subjectFilterRef.current = subjectFilter;
  const sentinelRef = useRef<HTMLDivElement>(null);
  const recordingsRef = useRef<Recording[]>([]);
  recordingsRef.current = recordings;
  // Track in-flight fetches so the IntersectionObserver can't kick off a
  // cascade of paginated requests during the initial load.
  const fetchInFlightRef = useRef(false);

  const fetchRecordings = useCallback(async (mode: "initial" | "more" | "poll" = "initial", before?: string) => {
    if (fetchInFlightRef.current && mode !== "poll") return;
    fetchInFlightRef.current = true;
    if (mode === "more") setLoadingMore(true);
    else if (mode === "initial") setRefreshing(true);

    try {
      const params = new URLSearchParams({ limit: "20" });
      const fromVal = filterFromRef.current;
      const toVal = filterToRef.current;
      const subjectVal = subjectFilterRef.current;
      if (before) {
        params.set("before", before);
      } else if (toVal) {
        params.set("before", toVal.replace("T", " "));
      }
      if (fromVal) params.set("after", fromVal.replace("T", " "));
      if (subjectVal !== "all") params.set("subject", subjectVal);

      const res = await fetch(`${baseUrl}/recordings?${params}`);
      const data = await res.json();
      const items: Recording[] = data.recordings;
      const more: boolean = data.has_more;

      if (mode === "more") {
        setRecordings((prev) => [...prev, ...items]);
        setHasMore(more);
      } else if (mode === "poll") {
        setRecordings((prev) => {
          if (prev.length === 0) return items;
          const fresh = new Map(items.map((r) => [r.id, r]));
          // Replace existing rows with fresh copies so newly-analyzed
          // has_cat / has_human flips show up without a hard reload.
          const updated = prev.map((r) => fresh.get(r.id) ?? r);
          const existingIds = new Set(prev.map((r) => r.id));
          const newItems = items.filter((r) => !existingIds.has(r.id));
          return [...newItems, ...updated];
        });
      } else {
        setRecordings(items);
        setHasMore(more);
      }
    } catch (err) {
      console.error("Failed to fetch recordings:", err);
    } finally {
      setLoading(false);
      setLoadingMore(false);
      setRefreshing(false);
      fetchInFlightRef.current = false;
    }
  }, [baseUrl]);

  useEffect(() => {
    fetchRecordings("initial");
    const interval = setInterval(() => fetchRecordings("poll"), 30000);
    return () => clearInterval(interval);
  }, [fetchRecordings]);

  useEffect(() => {
    fetchRecordings("initial");
  }, [subjectFilter, fetchRecordings]);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (
          entries[0].isIntersecting &&
          hasMore &&
          !loadingMore &&
          !fetchInFlightRef.current
        ) {
          const lastRec = recordingsRef.current[recordingsRef.current.length - 1];
          if (lastRec) fetchRecordings("more", lastRec.timestamp);
        }
      },
      { threshold: 0.1 }
    );

    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, loadingMore, fetchRecordings]);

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
    setDeleting(true);
    try {
      await fetch(`${baseUrl}/recordings`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Array.from(selected)),
      });
      setSelected(new Set());
      setEditing(false);
      await fetchRecordings("initial");
    } catch (err) {
      console.error("Failed to delete recordings:", err);
    } finally {
      setDeleting(false);
    }
  };

  const applyFilter = useCallback((from: string, to: string) => {
    filterFromRef.current = from;
    filterToRef.current = to;
    setFilterFrom(from);
    setFilterTo(to);
    // Don't clear `recordings` or flip the full-screen loader; keep the old
    // list visible until the refetch completes to avoid flicker.
    setTimeout(() => fetchRecordings("initial"), 0);
  }, [fetchRecordings]);

  const applyPreset = (from: string, to: string) => {
    applyFilter(from, to);
    setShowFilterDrawer(false);
  };

  const presetToday = () => {
    const now = new Date();
    applyPreset(toDatetimeLocal(new Date(now.getFullYear(), now.getMonth(), now.getDate())), "");
  };

  const presetYesterday = () => {
    const now = new Date();
    applyPreset(
      toDatetimeLocal(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)),
      toDatetimeLocal(new Date(now.getFullYear(), now.getMonth(), now.getDate()))
    );
  };

  const presetLast7Days = () => {
    const now = new Date();
    applyPreset(toDatetimeLocal(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7)), "");
  };

  const presetLast30Days = () => {
    const now = new Date();
    applyPreset(toDatetimeLocal(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 30)), "");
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
  const hasActiveFilter = hasDateFilter || subjectFilter !== 'all';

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
    >
      <span className="filter-icon">&#x25BD;</span>
      {hasActiveFilter && <span className="filter-dot" />}
    </button>
  );

  const filterDrawer = (
    <div className={`filter-drawer-wrapper${showFilterDrawer ? " open" : ""}`}>
      <div className="filter-drawer">
      <div className="filter-drawer-body">
        <div className="filter-section">
          <h4>Subject</h4>
          <div className="subject-filter">
            <button className={`subject-filter-btn ${subjectFilter === 'all' ? 'active' : ''}`} onClick={() => setSubjectFilter('all')}>All</button>
            <button className={`subject-filter-btn ${subjectFilter === 'human' ? 'active' : ''}`} onClick={() => setSubjectFilter('human')}>👤 Humans</button>
            <button className={`subject-filter-btn ${subjectFilter === 'cat' ? 'active' : ''}`} onClick={() => setSubjectFilter('cat')}>🐱 Cats</button>
          </div>
        </div>
        <div className="filter-section">
          <h4>Date presets</h4>
          <div className="filter-presets">
            <button className="filter-preset" onClick={presetToday}>Today</button>
            <button className="filter-preset" onClick={presetYesterday}>Yesterday</button>
            <button className="filter-preset" onClick={presetLast7Days}>Last 7d</button>
            <button className="filter-preset" onClick={presetLast30Days}>Last 30d</button>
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
          <button className="filter-clear" onClick={clearDateFilter}>Clear date filter</button>
        )}
      </div>
      </div>
    </div>
  );

  if (loading) {
    return <div className="recordings-loading">Loading recordings...</div>;
  }

  if (recordings.length === 0 && !loading) {
    if (hasActiveFilter) {
      return (
        <div className="recordings">
          <div className="recordings-header">
            <h2>Recordings {filterButton}</h2>
          </div>
          {filterDrawer}
          <div className="recordings-empty">No recordings match this filter.</div>
        </div>
      );
    }
    return (
      <div className="recordings-empty">
        No recordings yet. Motion-triggered recordings will appear here.
      </div>
    );
  }

  return (
    <div className="recordings">
      <div className="recordings-header">
        <h2>
          Recordings {filterButton}
          {refreshing && <span className="recordings-refreshing"> updating…</span>}
        </h2>
        <div className="recordings-header-actions">
          {editing && selected.size > 0 && (
            <button className="delete-button" onClick={deleteSelected} disabled={deleting}>
              {deleting ? "Deleting..." : `Delete (${selected.size})`}
            </button>
          )}
          <button className={`edit-button ${editing ? "active" : ""}`} onClick={toggleEditing}>
            {editing ? "Done" : "Edit"}
          </button>
        </div>
      </div>
      {filterDrawer}
      {editing && recordings.length > 1 && (
        <button className="select-all-button" onClick={selectAll}>
          {recordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
        </button>
      )}
      <ul className="recording-list">
        {recordings.map((rec) => (
          <li key={rec.id} className={`recording-item ${editing && selected.has(rec.id) ? "selected" : ""}`}>
            {editing && (
              <label className="recording-checkbox" onClick={(e) => e.stopPropagation()}>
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
                  src={`${baseUrl}/recordings/${rec.id}/thumbnail`}
                  alt=""
                />
              ) : (
                <span className="recording-icon">📹</span>
              )}
              <span className="recording-info">
                <span className="recording-time">{formatTimestamp(rec.timestamp)}</span>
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
