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

function RecordingList({ onSelect, baseUrl = "" }: Props) {
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState(false);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const recordingsRef = useRef<Recording[]>([]);
  recordingsRef.current = recordings;

  const fetchRecordings = useCallback(async (before?: string) => {
    const isLoadMore = !!before;
    if (isLoadMore) setLoadingMore(true);

    try {
      const params = new URLSearchParams({ limit: "20" });
      if (before) params.set("before", before);
      const res = await fetch(`${baseUrl}/recordings?${params}`);
      const data = await res.json();

      if (isLoadMore) {
        setRecordings((prev) => [...prev, ...data.recordings]);
      } else {
        setRecordings(data.recordings);
      }
      setHasMore(data.has_more);
    } catch (err) {
      console.error("Failed to fetch recordings:", err);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [baseUrl]);

  useEffect(() => {
    fetchRecordings();
    const interval = setInterval(() => fetchRecordings(), 30000);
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
            fetchRecordings(lastRec.timestamp);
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
      await fetchRecordings();
    } catch (err) {
      console.error("Failed to delete recordings:", err);
    } finally {
      setDeleting(false);
    }
  };

  if (loading) {
    return <div className="recordings-loading">Loading recordings...</div>;
  }

  if (recordings.length === 0) {
    return (
      <div className="recordings-empty">
        No recordings yet. Motion-triggered recordings will appear here.
      </div>
    );
  }

  return (
    <div className="recordings">
      <div className="recordings-header">
        <h2>Recordings</h2>
        {selected.size > 0 && (
          <div className="recordings-actions">
            <span className="selection-count">{selected.size} selected</span>
            <button className="delete-button" onClick={deleteSelected} disabled={deleting}>
              {deleting ? "Deleting..." : "🗑 Delete"}
            </button>
          </div>
        )}
      </div>
      {recordings.length > 1 && (
        <button className="select-all-button" onClick={selectAll}>
          {recordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
        </button>
      )}
      <ul className="recording-list">
        {recordings.map((rec) => (
          <li key={rec.id} className={`recording-item ${selected.has(rec.id) ? "selected" : ""}`}>
            <label className="recording-checkbox" onClick={(e) => e.stopPropagation()}>
              <input
                type="checkbox"
                checked={selected.has(rec.id)}
                onChange={() => toggleSelect(rec.id)}
              />
            </label>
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
