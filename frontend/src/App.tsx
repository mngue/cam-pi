import { useEffect, useLayoutEffect, useRef, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import { useTheme } from "./hooks/useTheme";
import { Camera, DetectionFrame, DetectionResult, Recording } from "./types";

// In dev mode the frontend runs on a different port than the backend.
// Use the same hostname but point directly at the backend port so
// we don't need a proxy and the MJPEG stream works reliably.
const LOCAL_BASE = import.meta.env.DEV
  ? `http://${window.location.hostname}:8000`
  : "";

function App() {
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [activeCamera, setActiveCamera] = useState<Camera | null>(null);
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(null);
  const [detectionResult, setDetectionResult] = useState<DetectionResult | null>(null);
  const [previewFrame, setPreviewFrame] = useState<{ frame: DetectionFrame; recordingId: string } | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [showSettings, setShowSettings] = useState(false);
  useTheme();
  const [streamTimeout, setStreamTimeout] = useState(() => {
    const stored = localStorage.getItem("stream_timeout");
    return stored ? parseInt(stored, 10) : 60;
  });

  useEffect(() => {
    fetch(`${LOCAL_BASE}/cameras`)
      .then((res) => res.json())
      .then((data: Camera[]) => {
        // In dev mode, local cameras have url:"" which resolves to the Vite
        // port. Rewrite them to point at the backend port directly.
        const patched = data.map((c) =>
          c.url === "" ? { ...c, url: LOCAL_BASE } : c
        );
        setCameras(patched);
        if (patched.length > 0) setActiveCamera(patched[0]);
      })
      .catch(() => {
        // Fallback: single local camera (backward compat)
        const fallback = { id: "local", name: "Camera", url: LOCAL_BASE };
        setCameras([fallback]);
        setActiveCamera(fallback);
      });
  }, []);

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

  useEffect(() => {
    if (!selectedRecording) {
      setDetectionResult(null);
      return;
    }
    fetch(`${baseUrl}/recordings/${selectedRecording.id}/detections`)
      .then(res => (res.ok ? res.json() : null))
      .then((data: DetectionResult | null) => setDetectionResult(data))
      .catch(() => setDetectionResult(null));
  }, [selectedRecording, baseUrl]);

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
          <button className="settings-gear" onClick={() => setShowSettings(true)}>&#x2699;</button>
        </div>
      </header>
      <main>
        {activeCamera && (
          <div className="main-layout">
            <div className="main-feed">
              <LiveFeed
                key={activeCamera.id}
                active={!selectedRecording}
                baseUrl={baseUrl}
                streamTimeout={streamTimeout}
              />
            </div>
            <div className="main-recordings">
              <RecordingList
                key={`rec-${activeCamera.id}`}
                onSelect={handleSelectRecording}
                baseUrl={baseUrl}
              />
            </div>
          </div>
        )}
        {selectedRecording && (
          <div className="modal-overlay" onClick={() => setSelectedRecording(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-header">
                <div className="modal-title-group">
                  <h3>{selectedRecording.timestamp}</h3>
                  <a
                    className="modal-download"
                    href={`${baseUrl}/recordings/${selectedRecording.id}`}
                    download
                    title="Download"
                  >⬇</a>
                </div>
                <button onClick={() => setSelectedRecording(null)}>✕</button>
              </div>
              <div className="modal-body">
                <video
                  ref={videoRef}
                  src={`${baseUrl}/recordings/${selectedRecording.id}`}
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
                          <div
                            key={frame.frame_index}
                            className="detection-frame"
                            title={tooltip}
                            onClick={() => setPreviewFrame({ frame, recordingId: selectedRecording.id })}
                          >
                            <img
                              src={`${baseUrl}/recordings/${selectedRecording.id}/frames/${frame.thumbnail}`}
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
                          </div>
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
          <div className="preview-overlay" onClick={() => setPreviewFrame(null)}>
            <img
              className="preview-img"
              src={`${baseUrl}/recordings/${previewFrame.recordingId}/frames/${previewFrame.frame.thumbnail}`}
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
      </main>
    </div>
  );
}

export default App;
