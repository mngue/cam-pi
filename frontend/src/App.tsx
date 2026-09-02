import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import HealthModal from "./components/HealthModal";
import { detectionFrameUrl, recordingVideoUrl } from "./api/mediaUrls";
import { useCameraRegistry } from "./hooks/useCameraRegistry";
import { useStatus } from "./hooks/useStatus";
import { useRecordingDetections } from "./hooks/useRecordingDetections";
import { useTheme } from "./hooks/useTheme";
import { useModalDialog } from "./hooks/useModalDialog";
import { Camera, DetectionFrame, Recording } from "./types";

// In dev mode the frontend runs on a different port than the backend.
// Use the same hostname but point directly at the backend port so
// we don't need a proxy and the MJPEG stream works reliably.
const LOCAL_BASE = import.meta.env.DEV
  ? `http://${window.location.hostname}:8000`
  : "";

type AppView = "live" | "recordings";

function App() {
  const [activeCamera, setActiveCamera] = useState<Camera | null>(null);
  const [activeView, setActiveView] = useState<AppView>("live");
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(null);
  const [previewFrame, setPreviewFrame] = useState<{ frame: DetectionFrame; recordingId: string } | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const recordingDialogRef = useRef<HTMLDivElement>(null);
  const previewDialogRef = useRef<HTMLDivElement>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showHealth, setShowHealth] = useState(false);
  useTheme();
  const [streamTimeout, setStreamTimeout] = useState(() => {
    const stored = localStorage.getItem("stream_timeout");
    return stored ? parseInt(stored, 10) : 60;
  });

  const cameraRegistryQuery = useCameraRegistry(LOCAL_BASE);
  const fallbackCamera = useMemo<Camera>(
    () => ({ id: "local", name: "Camera", url: LOCAL_BASE }),
    []
  );
  const cameras = useMemo(() => {
    if (cameraRegistryQuery.isError && !cameraRegistryQuery.isLoading) {
      return [fallbackCamera];
    }
    return cameraRegistryQuery.data ?? [];
  }, [
    cameraRegistryQuery.data,
    cameraRegistryQuery.isError,
    cameraRegistryQuery.isLoading,
    fallbackCamera,
  ]);

  useEffect(() => {
    if (cameras.length === 0) return;
    setActiveCamera((current) => {
      if (current && cameras.some((camera) => camera.id === current.id)) {
        return current;
      }
      return cameras[0];
    });
  }, [cameras]);

  const handleSelectRecording = (rec: Recording) => {
    setSelectedRecording({ ...rec, camera_id: activeCamera?.id });
  };

  useLayoutEffect(() => {
    if (selectedRecording) {
      const scrollY = window.scrollY;
      document.body.style.position = "fixed";
      document.body.style.top = `-${scrollY}px`;
      document.body.style.left = "0";
      document.body.style.right = "0";
      return () => {
        document.body.style.position = "";
        document.body.style.top = "";
        document.body.style.left = "";
        document.body.style.right = "";
        window.scrollTo(0, scrollY);
      };
    }
  }, [selectedRecording]);

  const baseUrl = activeCamera?.url ?? "";
  // The mode chip lives in the panel's tab row so it stays visible while
  // browsing recordings. LiveFeed polls the same query key, so mounting it
  // adds an observer rather than a second request.
  const panelStatusQuery = useStatus(baseUrl, 5000, Boolean(activeCamera));
  const panelMode = panelStatusQuery.data?.mode;
  // The detection strip is a few MB of annotated frames. Fetching it the moment
  // the modal opens puts it in a race with the video's first bytes over the
  // Pi's uplink, which is exactly the wrong trade: the strip is below the fold
  // and the video is what the user clicked. Wait until the video can play.
  // onError counts as ready too, so a clip that will not decode still shows
  // whatever the analyzer found in it.
  const [videoReady, setVideoReady] = useState(false);
  useEffect(() => {
    setVideoReady(false);
  }, [selectedRecording?.id]);
  const detectionsQuery = useRecordingDetections(
    baseUrl,
    videoReady ? selectedRecording?.id : undefined,
  );
  const detectionResult = detectionsQuery.data ?? null;
  useModalDialog(
    selectedRecording !== null && previewFrame === null,
    recordingDialogRef,
    () => setSelectedRecording(null),
  );
  useModalDialog(
    previewFrame !== null,
    previewDialogRef,
    () => setPreviewFrame(null),
  );

  return (
    <div className="app">
      <header>
        <div className="brand-group">
          <h1>Cat Cam</h1>
          <span>{activeCamera?.name ?? "Camera node"}</span>
        </div>
        {cameras.length > 1 && (
          <nav className="camera-tabs">
            {cameras.map((cam) => (
              <button
                key={cam.id}
                className={`camera-tab ${activeCamera?.id === cam.id ? "active" : ""}`}
                onClick={() => {
                  setActiveCamera(cam);
                  setSelectedRecording(null);
                }}
              >
                {cam.name}
              </button>
            ))}
          </nav>
        )}
        <div className="header-actions">
          <button className="stats-button" onClick={() => setShowHealth(true)}>Stats</button>
          <button
            className="settings-gear"
            onClick={() => setShowSettings(true)}
            aria-label="Open settings"
          >&#x2699;</button>
        </div>
      </header>
      <main>
        {activeCamera && (
          <div className="panel">
            <nav className="panel-tabs" aria-label="Camera views">
              <button
                className={`panel-tab ${activeView === "live" ? "active" : ""}`}
                onClick={() => {
                  setActiveView("live");
                  setSelectedRecording(null);
                }}
                aria-current={activeView === "live" ? "page" : undefined}
              >
                Live
              </button>
              <button
                className={`panel-tab ${activeView === "recordings" ? "active" : ""}`}
                onClick={() => {
                  setActiveView("recordings");
                  setSelectedRecording(null);
                }}
                aria-current={activeView === "recordings" ? "page" : undefined}
              >
                Recordings
              </button>
              <span className="status-indicator">
                {panelMode === "streaming" && <span className="dot live" />}
                {panelMode === "monitoring" && <span className="dot monitoring" />}
                {panelMode === "recording" && <span className="dot recording" />}
                {panelMode ?? "connecting\u2026"}
              </span>
            </nav>
            <div className="panel-body">
              {activeView === "live" ? (
                <LiveFeed
                  key={activeCamera.id}
                  active={!selectedRecording}
                  baseUrl={baseUrl}
                  cameraName={activeCamera.name}
                  streamTimeout={streamTimeout}
                />
              ) : (
                <RecordingList
                  key={`rec-${activeCamera.id}`}
                  onSelect={handleSelectRecording}
                  baseUrl={baseUrl}
                />
              )}
            </div>
          </div>
        )}
        {selectedRecording && (
          <div className="modal-overlay" onClick={() => setSelectedRecording(null)}>
            <div
              ref={recordingDialogRef}
              className="modal"
              role="dialog"
              aria-modal="true"
              aria-labelledby="recording-modal-title"
              tabIndex={-1}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="modal-header">
                <div className="modal-title-group">
                  <h3 id="recording-modal-title">{selectedRecording.timestamp}</h3>
                  <a
                    className="modal-download"
                    href={recordingVideoUrl(baseUrl, selectedRecording.id)}
                    download
                    title="Download"
                    aria-label="Download recording"
                  >⬇</a>
                </div>
                <button
                  data-autofocus
                  onClick={() => setSelectedRecording(null)}
                  aria-label="Close recording"
                >✕</button>
              </div>
              <div className="modal-body">
                <video
                  key={selectedRecording.id}
                  ref={videoRef}
                  src={recordingVideoUrl(baseUrl, selectedRecording.id)}
                  controls
                  autoPlay
                  className="modal-video"
                  onCanPlay={() => setVideoReady(true)}
                  onError={() => setVideoReady(true)}
                />
                {detectionResult && detectionResult.frames.length > 0 && (
                  <div className="detections-panel">
                    <h4 className="detections-panel-title">Detections</h4>
                    <div className="detection-frames">
                      {detectionResult.frames.map(frame => {
                        const classes = new Set(frame.detections.map(d => d.class));
                        const hasHuman = classes.has('person');
                        const hasCat = classes.has('cat');
                        const tooltip = frame.detections
                          .map(d => `${d.class === 'person' ? '👤' : '🐱'} ${Math.round(d.confidence * 100)}%`)
                          .join('  ');
                        return (
                          <button
                            type="button"
                            key={frame.frame_index}
                            className="detection-frame"
                            title={tooltip}
                            onClick={() => setPreviewFrame({ frame, recordingId: selectedRecording.id })}
                          >
                            <img
                              src={detectionFrameUrl(baseUrl, selectedRecording.id, frame.thumbnail)}
                              alt={`Detection at ${frame.timestamp_sec}s`}
                              className="detection-frame-img"
                              // The strip scrolls horizontally, so most of these
                              // are off screen on open.
                              loading="lazy"
                              decoding="async"
                            />
                            <div className="detection-frame-label">
                              <span className="detection-frame-time">{frame.timestamp_sec}s</span>
                              {(hasHuman || hasCat) && (
                                <span className="detection-frame-badges">
                                  {hasHuman && (
                                    <span className="badge badge-human badge-icon-only" title="Human">
                                      <img src="/human.jpeg" alt="Human" className="badge-icon" />
                                    </span>
                                  )}
                                  {hasCat && (
                                    <span className="badge badge-cat badge-icon-only" title="Cat">
                                      <img src="/cat.jpeg" alt="Cat" className="badge-icon" />
                                    </span>
                                  )}
                                </span>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
        {previewFrame && (
          <div
            ref={previewDialogRef}
            className="preview-overlay"
            role="dialog"
            aria-modal="true"
            aria-label="Detection frame preview"
            tabIndex={-1}
            onClick={() => setPreviewFrame(null)}
          >
            <img
              className="preview-img"
              src={detectionFrameUrl(baseUrl, previewFrame.recordingId, previewFrame.frame.thumbnail)}
              alt={`Detection at ${previewFrame.frame.timestamp_sec}s`}
              onClick={(e) => e.stopPropagation()}
            />
          </div>
        )}
        {showSettings && (
          <SettingsModal
            baseUrl={baseUrl}
            onClose={() => setShowSettings(false)}
            streamTimeout={streamTimeout}
            onStreamTimeoutChange={(val) => {
              setStreamTimeout(val);
              localStorage.setItem("stream_timeout", String(val));
            }}
          />
        )}
        {showHealth && (
          <HealthModal
            baseUrl={baseUrl}
            onClose={() => setShowHealth(false)}
          />
        )}
      </main>
    </div>
  );
}

export default App;
