import { useEffect, useMemo, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import HealthModal from "./components/HealthModal";
import RecordingModal from "./components/RecordingModal";
import { useCameraRegistry } from "./hooks/useCameraRegistry";
import { useStatus } from "./hooks/useStatus";
import { Camera, Recording } from "./types";
import { Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

// In dev mode the frontend runs on a different port than the backend.
// Use the same hostname but point directly at the backend port so
// we don't need a proxy and the MJPEG stream works reliably.
const LOCAL_BASE = import.meta.env.DEV
  ? `http://${window.location.hostname}:8000`
  : "";

type AppView = "live" | "recordings";

const STATUS_DOT: Record<string, string> = {
  streaming: "bg-status-live",
  monitoring: "bg-status-monitoring",
  recording: "bg-status-recording animate-pulse",
};

// Its own component so the per-second tick re-renders only the clock.
function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const interval = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(interval);
  }, []);
  return <span className="tabular-nums">{now.toLocaleString()}</span>;
}

function App() {
  const [activeCameraId, setActiveCameraId] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<AppView>("live");
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(
    null,
  );
  const [showSettings, setShowSettings] = useState(false);
  const [showHealth, setShowHealth] = useState(false);
  const [streamTimeout, setStreamTimeout] = useState(() => {
    const stored = localStorage.getItem("stream_timeout");
    return stored ? parseInt(stored, 10) : 60;
  });

  const cameraRegistryQuery = useCameraRegistry(LOCAL_BASE);
  const fallbackCamera = useMemo<Camera>(
    () => ({ id: "local", name: "Camera", url: LOCAL_BASE }),
    [],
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

  // Falls back to the first camera until one is picked, or when the picked
  // one drops out of the registry.
  const activeCamera: Camera | null =
    cameras.find((camera) => camera.id === activeCameraId) ??
    cameras[0] ??
    null;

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
    <div className="mx-auto min-h-screen max-w-[1200px] px-3 pb-8 sm:px-5">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b py-3">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="text-lg font-semibold">Cat Cam</h1>
          {cameras.length > 1 ? (
            <Select
              value={activeCamera?.id ?? ""}
              onValueChange={(id) => {
                const cam = cameras.find((c) => c.id === id);
                if (!cam) return;
                setActiveCameraId(cam.id);
                setSelectedRecording(null);
              }}
            >
              <SelectTrigger
                size="sm"
                className="min-w-0"
                aria-label="Select camera"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent position="popper">
                {cameras.map((cam) => (
                  <SelectItem key={cam.id} value={cam.id}>
                    {cam.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : (
            <span className="truncate text-sm text-muted-foreground">
              {activeCamera?.name ?? "Camera node"}
            </span>
          )}
        </div>
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowHealth(true)}
          >
            Stats
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            onClick={() => setShowSettings(true)}
            aria-label="Open settings"
          >
            <Settings />
          </Button>
        </div>
      </header>
      <main className="pt-4">
        {activeCamera && (
          <div>
            <div className="mb-4 flex items-center justify-between gap-3">
              <Tabs
                value={activeView}
                onValueChange={(v) => {
                  setActiveView(v as AppView);
                  setSelectedRecording(null);
                }}
              >
                <TabsList aria-label="Camera views">
                  <TabsTrigger value="live">Live</TabsTrigger>
                  <TabsTrigger value="recordings">Recordings</TabsTrigger>
                </TabsList>
              </Tabs>
              <div className="flex items-center gap-4 text-xs text-muted-foreground">
                <Clock />
                <span className="flex items-center gap-2 capitalize">
                  {panelMode && (
                    <span
                      className={cn(
                        "size-2 rounded-full",
                        STATUS_DOT[panelMode],
                      )}
                    />
                  )}
                  {panelMode ?? "connecting\u2026"}
                </span>
              </div>
            </div>
            {/* Rendered conditionally, not via TabsContent: an inactive
                LiveFeed must unmount so its MJPEG connection closes. */}
            {activeView === "live" ? (
              <LiveFeed
                key={activeCamera.id}
                active={!selectedRecording}
                baseUrl={baseUrl}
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
          <HealthModal baseUrl={baseUrl} onClose={() => setShowHealth(false)} />
        )}
      </main>
    </div>
  );
}

export default App;
