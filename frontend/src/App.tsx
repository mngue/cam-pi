import { useEffect, useLayoutEffect, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import { useTheme } from "./hooks/useTheme";
import { Camera, Recording } from "./types";

function App() {
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [activeCamera, setActiveCamera] = useState<Camera | null>(null);
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const { theme, toggle } = useTheme();
  const [streamTimeout, setStreamTimeout] = useState(() => {
    const stored = localStorage.getItem("stream_timeout");
    return stored ? parseInt(stored, 10) : 60;
  });

  useEffect(() => {
    fetch("/cameras")
      .then((res) => res.json())
      .then((data: Camera[]) => {
        setCameras(data);
        if (data.length > 0) setActiveCamera(data[0]);
      })
      .catch(() => {
        // Fallback: single local camera (backward compat)
        const fallback = { id: "local", name: "Camera", url: "" };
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

  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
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
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
          <button className="theme-toggle" onClick={toggle} title="Toggle theme">
            {theme === "dark" ? "95" : "☾"}
          </button>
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
              <video
                src={`${baseUrl}/recordings/${selectedRecording.id}`}
                controls
                autoPlay
                className="modal-video"
              />
            </div>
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
