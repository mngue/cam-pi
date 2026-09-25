import { useEffect, useMemo, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import HealthModal from "./components/HealthModal";
import RecordingModal from "./components/RecordingModal";
import { useCameraRegistry } from "./hooks/useCameraRegistry";
import { useStatus } from "./hooks/useStatus";
import { Camera, Recording } from "./types";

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
  const [showSettings, setShowSettings] = useState(false);
  const [showHealth, setShowHealth] = useState(false);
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

  const baseUrl = activeCamera?.url ?? "";
  // The mode chip lives in the panel's tab row so it stays visible while
  // browsing recordings. LiveFeed polls the same query key, so mounting it
  // adds an observer rather than a second request.
  const panelStatusQuery = useStatus(baseUrl, 5000, Boolean(activeCamera));
  const panelMode = panelStatusQuery.data?.mode;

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
          <RecordingModal
            key={selectedRecording.id}
            recording={selectedRecording}
            baseUrl={baseUrl}
            onClose={() => setSelectedRecording(null)}
          />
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
