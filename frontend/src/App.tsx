import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import HealthModal from "./components/HealthModal";
import { detectionFrameUrl, recordingVideoUrl } from "./api/mediaUrls";
import { useCameraRegistry } from "./hooks/useCameraRegistry";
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
const RECORDINGS_COLLAPSED_KEY = "recordings_collapsed";

function App() {
  const [activeCamera, setActiveCamera] = useState<Camera | null>(null);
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
  const [recordingsCollapsed, setRecordingsCollapsed] = useState(() => (
    localStorage.getItem(RECORDINGS_COLLAPSED_KEY) === "true"
  ));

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

  useEffect(() => {
    localStorage.setItem(RECORDINGS_COLLAPSED_KEY, String(recordingsCollapsed));
  }, [recordingsCollapsed]);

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
  const detectionsQuery = useRecordingDetections(baseUrl, selectedRecording?.id);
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
          <div className={`main-layout ${recordingsCollapsed ? "recordings-collapsed" : ""}`}>
            <div className="main-feed">
              <LiveFeed
                key={activeCamera.id}
                active={!selectedRecording}
                baseUrl={baseUrl}
                cameraName={activeCamera.name}
                streamTimeout={streamTimeout}
              />
            </div>
            <div className="main-recordings">
              {recordingsCollapsed ? (
                <button
                  className="recordings-collapse-button"
                  onClick={() => setRecordingsCollapsed(false)}
                  title="Show recordings"
                  aria-label="Show recordings"
                  aria-expanded="false"
                >
                  <span className="recordings-collapse-icon">‹</span>
                </button>
              ) : (
                <RecordingList
                  key={`rec-${activeCamera.id}`}
                  onSelect={handleSelectRecording}
                  baseUrl={baseUrl}
                  onCollapse={() => setRecordingsCollapsed(true)}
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
                  ref={videoRef}
                  src={recordingVideoUrl(baseUrl, selectedRecording.id)}
                  controls
                  autoPlay
                  className="modal-video"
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
