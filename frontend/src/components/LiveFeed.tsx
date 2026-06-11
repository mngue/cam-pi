import { useCallback, useEffect, useRef, useState } from "react";
import { stopStream as stopStreamRequest } from "../api/cameraApi";
import { ApiError } from "../api/client";
import { snapshotUrl, stopStreamUrl, streamUrl } from "../api/mediaUrls";
import { useStartRecording, useStatus } from "../hooks/useStatus";
import type { Status } from "../types";

interface LiveFeedProps {
  active?: boolean;
  baseUrl?: string;
  streamTimeout?: number;
}

function LiveFeed({
  active = true,
  baseUrl = "",
  streamTimeout,
}: LiveFeedProps) {
  const STREAM_TIMEOUT_MS = (streamTimeout ?? 60) * 1000;
  const [streaming, setStreaming] = useState(true);
  const [streamKey, setStreamKey] = useState(Date.now());
  const [optimisticRecording, setOptimisticRecording] = useState(false);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const statusQuery = useStatus(baseUrl, 2000, true);
  const startRecordingMutation = useStartRecording(baseUrl);
  const refreshStatus = statusQuery.refetch;
  const baseStatus = statusQuery.data ?? null;
  const status: Status | null =
    optimisticRecording && baseStatus
      ? { ...baseStatus, mode: "recording" }
      : baseStatus;
  const error = statusQuery.isError ? "Failed to connect to camera" : null;

  const stopStream = useCallback(() => {
    // Blank the src before React unmounts the img — forces the browser to
    // immediately abort the TCP connection rather than leaving it dangling.
    if (imgRef.current) {
      imgRef.current.src = "";
    }
    setStreaming(false);
    stopStreamRequest(baseUrl).catch(() => {});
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
      navigator.sendBeacon(stopStreamUrl(baseUrl));
    };
    window.addEventListener("beforeunload", handleUnload);
    return () => {
      window.removeEventListener("beforeunload", handleUnload);
      navigator.sendBeacon(stopStreamUrl(baseUrl));
    };
  }, [baseUrl]);

  useEffect(() => {
    if (statusQuery.data && statusQuery.data.mode !== "recording") {
      setOptimisticRecording(false);
    }
  }, [statusQuery.data]);

  const handleResume = () => {
    setStreamKey(Date.now());
    setStreaming(true);
  };

  const handleSnapshot = async () => {
    try {
      const res = await fetch(snapshotUrl(baseUrl));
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

  const handleStartRecording = async () => {
    try {
      await startRecordingMutation.mutateAsync();
      setOptimisticRecording(true);
      await refreshStatus();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setOptimisticRecording(true);
        await refreshStatus();
        return;
      }
      console.error("Start recording failed:", err);
    }
  };

  const isLive = streaming && active;
  const isRecording = status?.mode === "recording";
  const recordingStarting = startRecordingMutation.isPending;

  return (
    <div className="live-feed">
      <div className="feed-header">
        <div className="feed-title">
          <span className="feed-title-kicker">Live</span>
          <span>Camera Feed</span>
        </div>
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
              src={streamUrl(baseUrl, streamKey)}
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
          <button
            className="toolbar-button"
            onClick={handleSnapshot}
            title="Save snapshot"
          >
            📷
          </button>
          <button
            className="toolbar-button record-button"
            onClick={handleStartRecording}
            disabled={isRecording || recordingStarting}
            title={isRecording ? "Recording in progress" : "Start recording"}
          >
            REC
          </button>
        </div>
      )}
    </div>
  );
}

export default LiveFeed;
