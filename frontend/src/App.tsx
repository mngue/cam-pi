import { useEffect, useMemo, useState } from "react";
import CameraDashboard from "./components/CameraDashboard";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import SettingsModal from "./components/SettingsModal";
import HealthModal from "./components/HealthModal";
import ClipPlaybackModal from "./components/ClipPlaybackModal";
import { useCameraRegistry } from "./hooks/useCameraRegistry";
import { DASHBOARD_HREF, useHashCameraId } from "./hooks/useHashRoute";
import { useStatus } from "./hooks/useStatus";
import { Camera, Recording } from "./types";
import { ChevronLeft, Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { STATUS_DOT } from "@/lib/status";
import { cn } from "@/lib/utils";

// In dev mode the frontend runs on a different port than the backend.
// Use the same hostname but point directly at the backend port so
// we don't need a proxy and the MJPEG stream works reliably.
const LOCAL_BASE = import.meta.env.DEV
  ? `http://${window.location.hostname}:8000`
  : "";

type AppView = "live" | "recordings";

// Teal-tinted active tab; the shadcn default is a neutral gray pill.
const ACTIVE_TAB =
  "dark:data-active:border-primary/30 dark:data-active:bg-primary/15 dark:data-active:text-primary";

// Its own component so the per-second tick re-renders only the clock.
function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const interval = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(interval);
  }, []);
  return <span className="tabular-nums">{now.toLocaleString()}</span>;
}

// Keyed by camera id in App, so switching cameras starts back on Live with
// no recording open.
// The all-cameras feed jupiter serves: a synthetic camera whose "recordings"
// are every camera's, interleaved. It has no live view.
export const ALL_CAMERAS_ID = "all";

function CameraView({
  camera,
  cameras,
  streamTimeout,
}: {
  camera: Camera;
  cameras: Camera[];
  streamTimeout: number;
}) {
  const isFeed = camera.id === ALL_CAMERAS_ID;
  const [activeView, setActiveView] = useState<AppView>(
    isFeed ? "recordings" : "live",
  );
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(
    null,
  );
  const baseUrl = camera.url;
  // The mode chip lives in the panel's tab row so it stays visible while
  // browsing recordings. LiveFeed polls the same query key, so mounting it
  // adds an observer rather than a second request.
  const panelStatusQuery = useStatus(baseUrl, 5000);
  const panelMode = panelStatusQuery.data?.mode;
  // On jupiter clips are kept by retention; the Pi UI is where you delete.
  const canDelete = panelStatusQuery.data?.role !== "archive";
  // A feed row's media lives under its own camera's prefix, not the feed's.
  const cameraUrlFor = isFeed
    ? (rec: Recording) =>
        cameras.find((c) => c.id === rec.camera_id)?.url ?? baseUrl
    : undefined;
  const playbackBaseUrl = selectedRecording
    ? (cameraUrlFor?.(selectedRecording) ?? baseUrl)
    : baseUrl;

  return (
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
            {!isFeed && (
              <TabsTrigger value="live" className={ACTIVE_TAB}>
                Live
              </TabsTrigger>
            )}
            <TabsTrigger value="recordings" className={ACTIVE_TAB}>
              Recordings
            </TabsTrigger>
          </TabsList>
        </Tabs>
        <div className="flex items-center gap-4 text-xs text-muted-foreground">
          <Clock />
          <span className="flex items-center gap-2 capitalize">
            {panelMode && (
              <span
                className={cn("size-2 rounded-full", STATUS_DOT[panelMode])}
              />
            )}
            {panelMode ?? "connecting\u2026"}
          </span>
        </div>
      </div>
      {/* Rendered conditionally, not via TabsContent: an inactive
          LiveFeed must unmount so its MJPEG connection closes. */}
      {activeView === "live" && !isFeed ? (
        <LiveFeed
          active={!selectedRecording}
          baseUrl={baseUrl}
          streamTimeout={streamTimeout}
        />
      ) : (
        <RecordingList
          onSelect={(rec) =>
            setSelectedRecording({
              ...rec,
              camera_id: rec.camera_id ?? camera.id,
            })
          }
          baseUrl={baseUrl}
          canDelete={canDelete}
          cameraUrlFor={cameraUrlFor}
        />
      )}
      {selectedRecording && (
        <ClipPlaybackModal
          key={`${selectedRecording.camera_id}/${selectedRecording.id}`}
          recording={selectedRecording}
          baseUrl={playbackBaseUrl}
          onClose={() => setSelectedRecording(null)}
        />
      )}
    </div>
  );
}

function App() {
  const hashCameraId = useHashCameraId();
  const [showSettings, setShowSettings] = useState(false);
  const [showHealth, setShowHealth] = useState(false);
  const [streamTimeout, setStreamTimeout] = useState(() => {
    const stored = localStorage.getItem("stream_timeout");
    return stored ? parseInt(stored, 10) : 60;
  });

  const cameraRegistryQuery = useCameraRegistry(LOCAL_BASE);
  // Whoever served the page: a Pi, or jupiter (role "archive"), which also
  // offers every camera's clips as one feed.
  const localStatusQuery = useStatus(LOCAL_BASE, 30_000);
  const isArchive = localStatusQuery.data?.role === "archive";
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
  // Kept out of `cameras`: the dashboard's per-camera queries (status, last
  // cat sighting) must not run against the feed, whose answers would
  // double-count every camera's.
  const feedCamera = useMemo<Camera | null>(
    () =>
      isArchive && cameras.length > 0
        ? { id: ALL_CAMERAS_ID, name: "All cameras", url: LOCAL_BASE }
        : null,
    [isArchive, cameras.length],
  );

  // No camera in the hash (or one that left the registry) means the
  // dashboard: nothing streams until a camera is picked.
  const activeCamera: Camera | null =
    cameras.find((camera) => camera.id === hashCameraId) ??
    (feedCamera && feedCamera.id === hashCameraId ? feedCamera : null);
  const baseUrl = activeCamera?.url ?? "";

  return (
    <div className="mx-auto min-h-screen max-w-[1200px] px-3 pb-8 sm:px-5">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b py-3">
        <div className="flex min-w-0 items-center gap-2">
          {activeCamera && (
            <Button
              variant="ghost"
              size="icon-sm"
              asChild
              aria-label="Back to all cameras"
            >
              <a href={DASHBOARD_HREF}>
                <ChevronLeft />
              </a>
            </Button>
          )}
          <h1 className="text-lg font-semibold">
            <a href={DASHBOARD_HREF} className="hover:text-primary">
              Cat Cam
            </a>
          </h1>
          {activeCamera && (
            <span className="truncate text-sm text-muted-foreground">
              / {activeCamera.name}
            </span>
          )}
        </div>
        {activeCamera && (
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
        )}
      </header>
      <main className="pt-4">
        {activeCamera ? (
          <CameraView
            key={activeCamera.id}
            camera={activeCamera}
            cameras={cameras}
            streamTimeout={streamTimeout}
          />
        ) : (
          <CameraDashboard
            cameras={cameras}
            feedCamera={feedCamera}
            loading={cameraRegistryQuery.isLoading}
          />
        )}
        {activeCamera && showSettings && (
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
        {activeCamera && showHealth && (
          <HealthModal baseUrl={baseUrl} onClose={() => setShowHealth(false)} />
        )}
      </main>
    </div>
  );
}

export default App;
