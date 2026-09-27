import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { snapshotUrl, streamUrl } from "../api/mediaUrls";
import { useStartRecording, useStatus } from "../hooks/useStatus";
import type { Status } from "../types";
import { Camera, Pause, Play } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface LiveFeedProps {
  active?: boolean;
  baseUrl?: string;
  cameraName?: string;
  streamTimeout?: number;
}

function LiveFeed({
  active = true,
  baseUrl = "",
  cameraName = "Camera",
  streamTimeout,
}: LiveFeedProps) {
  const STREAM_TIMEOUT_MS = (streamTimeout ?? 60) * 1000;
  const [streaming, setStreaming] = useState(true);
  const [streamKey, setStreamKey] = useState(() => Date.now());
  // When a start-recording request was accepted. Until a status newer than
  // that arrives, show the camera as recording rather than flicker back.
  const [recordingRequestedAt, setRecordingRequestedAt] = useState(0);
  const [now, setNow] = useState(() => new Date());
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const statusQuery = useStatus(baseUrl, 2000, true);
  const startRecordingMutation = useStartRecording(baseUrl);
  const refreshStatus = statusQuery.refetch;
  const baseStatus = statusQuery.data ?? null;
  const optimisticRecording = statusQuery.dataUpdatedAt < recordingRequestedAt;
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
  }, []);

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
  }, [STREAM_TIMEOUT_MS, clearStreamTimeout, stopStream]);

  // Auto-timeout: pause stream after 1 minute
  useEffect(() => {
    if (streaming && active) {
      startStreamTimeout();
    }
    return clearStreamTimeout;
  }, [streaming, active, startStreamTimeout, clearStreamTimeout]);

  // Pause stream when not active (e.g. viewing a recording), so it stays
  // paused until resumed. The img is already gone once isLive is false.
  if (!active && streaming) {
    setStreaming(false);
  }

  useEffect(() => {
    if (!streaming || !active) return;
    const interval = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(interval);
  }, [streaming, active]);

  const handleResume = () => {
    setNow(new Date());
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
      setRecordingRequestedAt(Date.now());
      await refreshStatus();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setRecordingRequestedAt(Date.now());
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
    <div className="space-y-3">
      <div className="relative overflow-hidden rounded-lg border bg-black">
        {error ? (
          <div className="flex aspect-video items-center justify-center p-8 text-sm text-destructive">
            {error}
          </div>
        ) : isLive ? (
          <div className="relative">
            <img
              ref={imgRef}
              src={streamUrl(baseUrl, streamKey)}
              alt="Live camera feed"
              className="block w-full"
            />
            <div className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between gap-4 bg-linear-to-b from-black/60 to-transparent p-3 text-xs text-white [text-shadow:0_1px_3px_rgb(0_0_0/0.9)]">
              <div className="flex flex-col gap-0.5">
                <strong className="text-sm font-semibold">{cameraName}</strong>
                <span>{now.toLocaleString()}</span>
              </div>
              {isRecording && (
                <Badge className="animate-pulse bg-status-recording text-white">
                  REC
                </Badge>
              )}
            </div>
          </div>
        ) : (
          <div className="flex aspect-video items-center justify-center">
            <Button onClick={handleResume}>
              <Play />
              Resume Live Feed
            </Button>
          </div>
        )}
      </div>
      {isLive && (
        <div className="flex justify-center gap-2">
          <Button
            variant="outline"
            size="icon"
            onClick={stopStream}
            title="Pause"
            aria-label="Pause live feed"
          >
            <Pause />
          </Button>
          <Button
            variant="outline"
            size="icon"
            onClick={handleSnapshot}
            title="Save snapshot"
            aria-label="Save snapshot"
          >
            <Camera />
          </Button>
          <Button
            variant={isRecording ? "destructive" : "outline"}
            className={cn(!isRecording && "text-status-recording")}
            onClick={handleStartRecording}
            disabled={isRecording || recordingStarting}
            title={isRecording ? "Recording in progress" : "Start recording"}
            aria-label={
              isRecording ? "Recording in progress" : "Start recording"
            }
          >
            <span className="size-2 rounded-full bg-current" />
            REC
          </Button>
        </div>
      )}
    </div>
  );
}

export default LiveFeed;
