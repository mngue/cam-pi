import { useEffect, useState } from "react";

interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
}

interface Props {
  onSelect: (recording: Recording) => void;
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

function RecordingList({ onSelect }: Props) {
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchRecordings = async () => {
      try {
        const res = await fetch("/api/recordings");
        const data = await res.json();
        setRecordings(data);
      } catch (err) {
        console.error("Failed to fetch recordings:", err);
      } finally {
        setLoading(false);
      }
    };

    fetchRecordings();
    const interval = setInterval(fetchRecordings, 30000);
    return () => clearInterval(interval);
  }, []);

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
      <h2>Recordings</h2>
      <ul className="recording-list">
        {recordings.map((rec) => (
          <li key={rec.id} className="recording-item">
            <button onClick={() => onSelect(rec)} className="recording-button">
              <span className="recording-icon">📹</span>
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
    </div>
  );
}

export default RecordingList;
