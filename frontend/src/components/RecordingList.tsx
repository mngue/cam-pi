import { useCallback, useEffect, useRef, useState } from "react";
import { Recording } from "../types";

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

function toDatetimeLocal(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function RecordingList({ onSelect, baseUrl = "" }: Props) {
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [filterFrom, setFilterFrom] = useState("");
  const [filterTo, setFilterTo] = useState("");
  const [showFilterModal, setShowFilterModal] = useState(false);
  const [subjectFilter, setSubjectFilter] = useState<'all' | 'human' | 'cat'>('all');
  const [draftFrom, setDraftFrom] = useState("");
  const [draftTo, setDraftTo] = useState("");
  const filterFromRef = useRef("");
  const filterToRef = useRef("");
  filterFromRef.current = filterFrom;
  filterToRef.current = filterTo;
  const sentinelRef = useRef<HTMLDivElement>(null);
  const recordingsRef = useRef<Recording[]>([]);
  recordingsRef.current = recordings;

  const fetchRecordings = useCallback(async (mode: "initial" | "more" | "poll" = "initial", before?: string) => {
    if (mode === "more") setLoadingMore(true);

    try {
      const params = new URLSearchParams({ limit: "20" });
      const fromVal = filterFromRef.current;
      const toVal = filterToRef.current;
      if (before) {
        params.set("before", before);
      } else if (toVal) {
        params.set("before", toVal.replace("T", " "));
      }
      if (fromVal) params.set("after", fromVal.replace("T", " "));

      const res = await fetch(`${baseUrl}/recordings?${params}`);
      const data = await res.json();
      const items: Recording[] = data.recordings;
      const more: boolean = data.has_more;

      if (mode === "more") {
        setRecordings((prev) => [...prev, ...items]);
        setHasMore(more);
      } else if (mode === "poll") {
        // Prepend any new recordings without replacing existing ones
        setRecordings((prev) => {
          if (prev.length === 0) return items;
          const existingIds = new Set(prev.map((r) => r.id));
          const newItems = items.filter((r) => !existingIds.has(r.id));
          return newItems.length > 0 ? [...newItems, ...prev] : prev;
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
    }
  }, [baseUrl]);

  useEffect(() => {
    fetchRecordings("initial");
    const interval = setInterval(() => fetchRecordings("poll"), 30000);
    return () => clearInterval(interval);
  }, [fetchRecordings]);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && hasMore && !loadingMore) {
          const lastRec = recordingsRef.current[recordingsRef.current.length - 1];
          if (lastRec) {
            fetchRecordings("more", lastRec.timestamp);
          }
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
    // Operate on the filtered list so hidden recordings are never inadvertently selected
    const allSelected = filteredRecordings.every((r) => selected.has(r.id));
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) {
        filteredRecordings.forEach((r) => next.delete(r.id));
      } else {
        filteredRecordings.forEach((r) => next.add(r.id));
      }
      return next;
    });
  };

  const toggleEditing = () => {
    if (editing) {
      setSelected(new Set());
    }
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
    setRecordings([]);
    setHasMore(false);
    setLoading(true);
    setTimeout(() => fetchRecordings("initial"), 0);
  }, [fetchRecordings]);

  const clearFilter = () => {
    applyFilter("", "");
    setShowFilterModal(false);
  };

  const hasFilter = !!(filterFrom || filterTo);
  const filteredRecordings = recordings.filter(rec => {
    if (subjectFilter === 'human') return rec.has_human;
    if (subjectFilter === 'cat') return rec.has_cat;
    return true;
  });

  const openFilterModal = () => {
    setDraftFrom(filterFrom);
    setDraftTo(filterTo);
    setShowFilterModal(true);
  };

  const applyPreset = (from: string, to: string) => {
    applyFilter(from, to);
    setShowFilterModal(false);
  };

  const presetToday = () => {
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    applyPreset(toDatetimeLocal(start), "");
  };

  const presetYesterday = () => {
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    const end = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    applyPreset(toDatetimeLocal(start), toDatetimeLocal(end));
  };

  const presetLast7Days = () => {
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7);
    applyPreset(toDatetimeLocal(start), "");
  };

  const presetLast30Days = () => {
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 30);
    applyPreset(toDatetimeLocal(start), "");
  };

  const saveCustomRange = () => {
    applyFilter(draftFrom, draftTo);
    setShowFilterModal(false);
  };

  const filterModal = showFilterModal ? (
    <div className="modal-overlay" onClick={() => setShowFilterModal(false)}>
      <div className="modal filter-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Filter Recordings</h3>
          <button onClick={() => setShowFilterModal(false)}>&times;</button>
        </div>
        <div className="filter-modal-body">
          <div className="filter-section">
            <h4>Presets</h4>
            <div className="filter-presets">
              <button className="filter-preset" onClick={presetToday}>Today</button>
              <button className="filter-preset" onClick={presetYesterday}>Yesterday</button>
              <button className="filter-preset" onClick={presetLast7Days}>Last 7d</button>
              <button className="filter-preset" onClick={presetLast30Days}>Last 30d</button>
            </div>
          </div>
          <div className="filter-section">
            <h4>Custom Range</h4>
            <div className="filter-range">
              <label>
                From
                <input
                  type="datetime-local"
                  value={draftFrom}
                  onChange={(e) => setDraftFrom(e.target.value)}
                />
              </label>
              <label>
                To
                <input
                  type="datetime-local"
                  value={draftTo}
                  onChange={(e) => setDraftTo(e.target.value)}
                />
              </label>
            </div>
            <div className="filter-modal-actions">
              <button className="filter-modal-cancel" onClick={() => setShowFilterModal(false)}>Cancel</button>
              <button className="filter-modal-save" onClick={saveCustomRange}>Apply</button>
            </div>
          </div>
          {hasFilter && (
            <button className="filter-clear" onClick={clearFilter}>Clear Filter</button>
          )}
        </div>
      </div>
    </div>
  ) : null;

  const filterButton = (
    <button className={`filter-button ${hasFilter ? "active" : ""}`} onClick={openFilterModal} title="Filter recordings">
      <span className="filter-icon">&#x25BD;</span>
      {hasFilter && <span className="filter-dot" />}
    </button>
  );

  if (loading) {
    return <div className="recordings-loading">Loading recordings...</div>;
  }

  if (recordings.length === 0 && !loading) {
    if (filterFrom || filterTo) {
      return (
        <div className="recordings">
          <div className="recordings-header">
            <h2>Recordings {filterButton}</h2>
          </div>
          {filterModal}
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
        <h2>Recordings {filterButton}</h2>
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
      {filterModal}
      <div className="subject-filter">
        <button
          className={`subject-filter-btn ${subjectFilter === 'all' ? 'active' : ''}`}
          onClick={() => setSubjectFilter('all')}
        >All</button>
        <button
          className={`subject-filter-btn ${subjectFilter === 'human' ? 'active' : ''}`}
          onClick={() => setSubjectFilter('human')}
        >👤 Humans</button>
        <button
          className={`subject-filter-btn ${subjectFilter === 'cat' ? 'active' : ''}`}
          onClick={() => setSubjectFilter('cat')}
        >🐱 Cats</button>
      </div>
      {editing && filteredRecordings.length > 1 && (
        <button className="select-all-button" onClick={selectAll}>
          {filteredRecordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
        </button>
      )}
      <ul className="recording-list">
        {filteredRecordings.map((rec) => (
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
              <span className="recording-badges">
                {rec.has_human && <span className="badge badge-human" title="Human detected">👤</span>}
                {rec.has_cat && <span className="badge badge-cat" title="Cat detected">🐱</span>}
              </span>
              <span className="recording-info">
                <span className="recording-time">{rec.timestamp}</span>
                <span className="recording-meta">
                  {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
                </span>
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
