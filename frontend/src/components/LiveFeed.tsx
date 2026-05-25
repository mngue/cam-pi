import { useCallback, useEffect, useRef, useState } from "react";

interface Status {
  mode: string;
  viewer_count: number;
  recording_count: number;
}

interface LiveFeedProps {
  active?: boolean;
  baseUrl?: string;
  streamTimeout?: number;
}

function LiveFeed({ active = true, baseUrl = "", streamTimeout }: LiveFeedProps) {
  const STREAM_TIMEOUT_MS = (streamTimeout ?? 60) * 1000;
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(true);
  const [streamKey, setStreamKey] = useState(Date.now());
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);

  const stopStream = useCallback(() => {
    // Blank the src before React unmounts the img — forces the browser to
    // immediately abort the TCP connection rather than leaving it dangling.
    if (imgRef.current) {
      imgRef.current.src = "";
    }
    setStreaming(false);
    fetch(`${baseUrl}/stream/stop`, { method: "POST" }).catch(() => {});
  }, [baseUrl]);

  const clearStreamTimeout = useCallback(() => {
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
  }, []);

  const startStreamTimeout = useCallback(() => {
    clearStreamTimeout();
    timeoutRef.current = setTimeout(() => {
      stopStream();
    }, STREAM_TIMEOUT_MS);
  }, [clearStreamTimeout, stopStream]);

  // Auto-timeout: pause stream after 1 minute
  useEffect(() => {
    if (streaming && active) {
      startStreamTimeout();
    }
    return clearStreamTimeout;
  }, [streaming, active, startStreamTimeout, clearStreamTimeout]);

  // Pause stream when not active (e.g. viewing a recording)
  useEffect(() => {
    if (!active) {
      stopStream();
    }
  }, [active, stopStream]);

  // Notify backend on page close/navigate and on unmount (camera switch)
  useEffect(() => {
    const handleUnload = () => {
      navigator.sendBeacon(`${baseUrl}/stream/stop`);
    };
    window.addEventListener("beforeunload", handleUnload);
    return () => {
      window.removeEventListener("beforeunload", handleUnload);
      navigator.sendBeacon(`${baseUrl}/stream/stop`);
    };
  }, [baseUrl]);

  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const res = await fetch(`${baseUrl}/status`);
        const data = await res.json();
        setStatus(data);
      } catch {
        setError("Failed to connect to camera");
      }
    };

    fetchStatus();
    const interval = setInterval(fetchStatus, 2000);
    return () => clearInterval(interval);
  }, [baseUrl]);

  const handleResume = () => {
    setStreamKey(Date.now());
    setStreaming(true);
  };

  const handleSnapshot = async () => {
    try {
      const res = await fetch(`${baseUrl}/snapshot`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `catcam-${Date.now()}.jpg`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("Snapshot failed:", err);
    }
  };

  const isLive = streaming && active;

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
        ) : isLive ? (
          <div className="feed-live" onClick={stopStream}>
            <img
              ref={imgRef}
              src={`${baseUrl}/stream?t=${streamKey}`}
              alt="Live camera feed"
              className="feed-image"
            />
            <div className="feed-pause-hint">❚❚</div>
          </div>
        ) : (
          <div className="feed-paused">
            <button className="resume-button" onClick={handleResume}>
              ▶ Resume Live Feed
            </button>
          </div>
        )}
      </div>
      {isLive && (
        <div className="feed-toolbar">
          <button className="toolbar-button" onClick={stopStream} title="Pause">
            ❚❚
          </button>
          <button className="toolbar-button" onClick={handleSnapshot} title="Save snapshot">
            📷
          </button>
        </div>
      )}
    </div>
  );
}

export default LiveFeed;
