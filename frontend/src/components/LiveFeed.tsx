import { useEffect, useState } from "react";

interface Status {
  mode: string;
  viewer_count: number;
  recording_count: number;
}

function LiveFeed() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const res = await fetch("/api/status");
        const data = await res.json();
        setStatus(data);
      } catch {
        setError("Failed to connect to camera");
      }
    };

    fetchStatus();
    const interval = setInterval(fetchStatus, 5000);
    return () => clearInterval(interval);
  }, []);

  return (
    <div className="live-feed">
      <div className="feed-header">
        <span className="status-indicator">
          {status?.mode === "streaming" && <span className="dot live" />}
          {status?.mode === "monitoring" && <span className="dot monitoring" />}
          {status?.mode === "recording" && <span className="dot recording" />}
          {status?.mode ?? "connecting..."}
        </span>
      </div>
      <div className="feed-container">
        {error ? (
          <div className="feed-error">{error}</div>
        ) : (
          <img
            src="/api/stream"
            alt="Live camera feed"
            className="feed-image"
          />
        )}
      </div>
    </div>
  );
}

export default LiveFeed;
