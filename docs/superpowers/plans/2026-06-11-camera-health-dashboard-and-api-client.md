# Camera Health Dashboard And API Client Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `Stats` modal for camera/system health and consolidate frontend JSON API calls through React Query and a shared API client.

**Architecture:** The backend extends `GET /status` with a nested `health` object while preserving existing top-level fields. The frontend installs TanStack React Query, moves JSON requests into typed API functions plus resource-specific hooks, and renders a header `Stats` button that opens a `Camera Health` modal using the shared status hook.

**Tech Stack:** Python 3.13, FastAPI, psutil, pytest, React 18, TypeScript, Vite, `@tanstack/react-query`, pnpm.

---

## File Structure

- Create `backend/health.py`: pure health snapshot helpers and recent warning/error log buffer.
- Modify `backend/camera.py`: expose a public `is_audio_available()` wrapper around the existing ALSA probe.
- Modify `backend/state.py`: track backend start time and expose `get_health()` from the state machine.
- Modify `backend/main.py`: install recent-error logging handler and include `health` in `/status`.
- Create `backend/tests/test_health.py`: unit tests for health snapshot fallback behavior and recent-error cap.
- Create `backend/tests/test_status_health.py`: endpoint-level `/status` shape test with fakes.
- Modify `frontend/package.json` and `frontend/pnpm-lock.yaml`: add `@tanstack/react-query`.
- Modify `frontend/src/main.tsx`: add `QueryClientProvider`.
- Create `frontend/src/api/client.ts`: shared JSON request helper and `ApiError`.
- Create `frontend/src/api/cameraApi.ts`: typed JSON endpoint functions.
- Create `frontend/src/api/mediaUrls.ts`: URL builders for non-JSON resources.
- Create `frontend/src/api/queryKeys.ts`: stable React Query key helpers.
- Create `frontend/src/hooks/useCameraRegistry.ts`: camera registry query with local dev URL patching.
- Create `frontend/src/hooks/useStatus.ts`: status polling and manual recording mutation.
- Create `frontend/src/hooks/useRecordingDetections.ts`: selected recording detections query.
- Create `frontend/src/hooks/useSettings.ts`: settings query/save mutation.
- Create `frontend/src/hooks/useRecordings.ts`: recordings infinite query and delete mutation.
- Modify `frontend/src/types.ts`: shared settings/status/health/recordings response types.
- Modify `frontend/src/App.tsx`: use camera registry/detection hooks and add `Stats` modal state.
- Modify `frontend/src/components/LiveFeed.tsx`: remove raw JSON fetches, use status hook and media URL helpers.
- Modify `frontend/src/components/RecordingList.tsx`: remove raw JSON fetch/delete, use recordings hook and media URL helpers.
- Modify `frontend/src/components/SettingsModal.tsx`: remove raw settings fetch/save, use settings hook.
- Create `frontend/src/components/HealthModal.tsx`: modal UI for health stats.
- Modify `frontend/src/index.css`: modal/stat card styles and responsive layout.

## Task 1: Backend Health Snapshot Helpers

**Files:**
- Create: `backend/health.py`
- Test: `backend/tests/test_health.py`

- [ ] **Step 1: Write failing tests for health snapshot and recent-error buffer**

Create `backend/tests/test_health.py`:

```python
import logging
import types


class FakeProcess:
    def __init__(self, rss=326 * 1_048_576):
        self._rss = rss

    def memory_info(self):
        return types.SimpleNamespace(rss=self._rss)


def test_build_health_snapshot_formats_values(monkeypatch, tmp_path):
    import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 18.234)
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=41.02))
    monkeypatch.setattr(health.psutil, "Process", lambda: FakeProcess())
    monkeypatch.setattr(
        health.psutil,
        "sensors_temperatures",
        lambda: {"cpu_thermal": [types.SimpleNamespace(current=58.18)]},
    )
    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: types.SimpleNamespace(
            total=128 * 1_073_741_824,
            used=86 * 1_073_741_824,
            free=42 * 1_073_741_824,
        ),
    )

    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=100.0,
        now=250.0,
        audio_available=True,
        last_recording_time="2026-06-10 08:14:00",
        recent_errors=[],
    )

    assert snapshot == {
        "cpu_percent": 18.2,
        "memory_percent": 41.0,
        "process_memory_mb": 326.0,
        "cpu_temp_c": 58.2,
        "disk_free_gb": 42.0,
        "disk_total_gb": 128.0,
        "backend_uptime_seconds": 150,
        "audio_available": True,
        "last_recording_time": "2026-06-10 08:14:00",
        "recent_errors": [],
    }


def test_build_health_snapshot_allows_missing_temperature(monkeypatch, tmp_path):
    import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 0.0)
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=0.0))
    monkeypatch.setattr(health.psutil, "Process", lambda: FakeProcess(rss=0))
    monkeypatch.setattr(health.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: types.SimpleNamespace(total=0, used=0, free=0),
    )

    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=10.0,
        now=10.0,
        audio_available=False,
        last_recording_time=None,
        recent_errors=[],
    )

    assert snapshot["cpu_temp_c"] is None
    assert snapshot["audio_available"] is False
    assert snapshot["last_recording_time"] is None


def test_recent_error_log_handler_keeps_latest_records():
    import health

    handler = health.RecentErrorLogHandler(capacity=2)
    logger = logging.getLogger("test-health-buffer")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    logger.info("ignored")
    logger.warning("first")
    logger.error("second")
    logger.warning("third")

    records = handler.records()
    assert [record["message"] for record in records] == ["second", "third"]
    assert [record["level"] for record in records] == ["ERROR", "WARNING"]
    assert all("timestamp" in record for record in records)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest -v tests/test_health.py`

Expected: FAIL with `ModuleNotFoundError: No module named 'health'`.

- [ ] **Step 3: Implement `backend/health.py`**

Create `backend/health.py`:

```python
import logging
import shutil
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil


def _round_or_none(value: float | int | None, digits: int = 1) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _cpu_temp_c() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None

    for key in ("cpu_thermal", "coretemp"):
        entries = temps.get(key)
        if entries:
            current = getattr(entries[0], "current", None)
            return _round_or_none(current)
    for entries in temps.values():
        if entries:
            current = getattr(entries[0], "current", None)
            return _round_or_none(current)
    return None


def build_health_snapshot(
    recordings_dir: Path,
    started_at: float,
    now: float,
    audio_available: bool,
    last_recording_time: str | None,
    recent_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    process = psutil.Process()
    memory = process.memory_info()
    system_memory = psutil.virtual_memory()
    disk = shutil.disk_usage(recordings_dir)

    return {
        "cpu_percent": _round_or_none(psutil.cpu_percent(interval=None)),
        "memory_percent": _round_or_none(system_memory.percent),
        "process_memory_mb": _round_or_none(memory.rss / 1_048_576),
        "cpu_temp_c": _cpu_temp_c(),
        "disk_free_gb": _round_or_none(disk.free / 1_073_741_824),
        "disk_total_gb": _round_or_none(disk.total / 1_073_741_824),
        "backend_uptime_seconds": max(0, int(now - started_at)),
        "audio_available": audio_available,
        "last_recording_time": last_recording_time,
        "recent_errors": recent_errors,
    }


class RecentErrorLogHandler(logging.Handler):
    def __init__(self, capacity: int = 5):
        super().__init__(level=logging.WARNING)
        self._records: deque[dict[str, str]] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord):
        if record.levelno < logging.WARNING:
            return
        self._records.append(
            {
                "timestamp": datetime.fromtimestamp(record.created).isoformat(timespec="seconds"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
        )

    def records(self) -> list[dict[str, str]]:
        return list(self._records)


recent_error_handler = RecentErrorLogHandler()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest -v tests/test_health.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/health.py backend/tests/test_health.py
git commit -m "feat: add backend health snapshot helper"
```

## Task 2: Extend `/status` With Health

**Files:**
- Modify: `backend/camera.py`
- Modify: `backend/state.py`
- Modify: `backend/main.py`
- Test: `backend/tests/test_status_health.py`

- [ ] **Step 1: Write failing `/status` shape test**

Create `backend/tests/test_status_health.py`:

```python
import importlib
import sys
import types

from fastapi.testclient import TestClient


class FakeStateValue:
    value = "monitoring"


class FakeStateMachine:
    state = FakeStateValue()
    viewer_count = 0

    def get_recordings(self, limit=0, before=None, after=None, subject=None):
        if limit == 1:
            return [{"timestamp": "2026-06-10 08:14:00"}]
        return [{"id": "one"}, {"id": "two"}]

    def get_health(self):
        return {
            "cpu_percent": 18.2,
            "memory_percent": 41.0,
            "process_memory_mb": 326.0,
            "cpu_temp_c": None,
            "disk_free_gb": 42.0,
            "disk_total_gb": 128.0,
            "backend_uptime_seconds": 150,
            "audio_available": True,
            "last_recording_time": "2026-06-10 08:14:00",
            "recent_errors": [],
        }


def test_status_includes_backward_compatible_fields_and_health(monkeypatch):
    fake_camera = types.ModuleType("camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_state = types.ModuleType("state")
    fake_state.get_state_machine = lambda: FakeStateMachine()

    monkeypatch.setitem(sys.modules, "camera", fake_camera)
    monkeypatch.setitem(sys.modules, "state", fake_state)
    sys.modules.pop("main", None)
    main = importlib.import_module("main")

    client = TestClient(main.app)
    response = client.get("/status")

    assert response.status_code == 200
    assert response.json() == {
        "mode": "monitoring",
        "viewer_count": 0,
        "recording_count": 2,
        "health": {
            "cpu_percent": 18.2,
            "memory_percent": 41.0,
            "process_memory_mb": 326.0,
            "cpu_temp_c": None,
            "disk_free_gb": 42.0,
            "disk_total_gb": 128.0,
            "backend_uptime_seconds": 150,
            "audio_available": True,
            "last_recording_time": "2026-06-10 08:14:00",
            "recent_errors": [],
        },
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest -v tests/test_status_health.py`

Expected: FAIL because `/status` has no `health` key.

- [ ] **Step 3: Expose audio availability in `backend/camera.py`**

Add this near `_alsa_device_exists`:

```python
def is_audio_available() -> bool:
    return _alsa_device_exists(AUDIO_DEVICE)
```

- [ ] **Step 4: Add `CameraStateMachine.get_health()`**

Modify `CameraStateMachine.__init__` in `backend/state.py`:

```python
self._started_at = time.time()
```

Add this method to `CameraStateMachine`:

```python
def get_health(self) -> dict:
    import health
    from camera import is_audio_available

    latest = self.get_recordings(limit=1)
    last_recording_time = latest[0]["timestamp"] if latest else None
    return health.build_health_snapshot(
        recordings_dir=self.recordings_dir,
        started_at=self._started_at,
        now=time.time(),
        audio_available=is_audio_available(),
        last_recording_time=last_recording_time,
        recent_errors=health.recent_error_handler.records(),
    )
```

- [ ] **Step 5: Install logging handler and extend `/status`**

Modify `backend/main.py` after logger configuration:

```python
from health import recent_error_handler

root_logger = logging.getLogger()
if recent_error_handler not in root_logger.handlers:
    root_logger.addHandler(recent_error_handler)
```

Modify `get_status()`:

```python
@app.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
        "health": sm.get_health(),
    }
```

- [ ] **Step 6: Run backend status and health tests**

Run: `cd backend && uv run pytest -v tests/test_health.py tests/test_status_health.py`

Expected: PASS.

- [ ] **Step 7: Run full backend tests**

Run: `cd backend && uv run pytest -v`

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add backend/camera.py backend/health.py backend/main.py backend/state.py backend/tests/test_health.py backend/tests/test_status_health.py
git commit -m "feat: expose health in camera status"
```

## Task 3: Install React Query And Add API Foundation

**Files:**
- Modify: `frontend/package.json`
- Modify: `frontend/pnpm-lock.yaml`
- Modify: `frontend/src/main.tsx`
- Create: `frontend/src/api/client.ts`
- Create: `frontend/src/api/cameraApi.ts`
- Create: `frontend/src/api/mediaUrls.ts`
- Create: `frontend/src/api/queryKeys.ts`
- Modify: `frontend/src/types.ts`

- [ ] **Step 1: Install dependency**

Run: `cd frontend && pnpm add @tanstack/react-query`

Expected: `package.json` gains `@tanstack/react-query` and `pnpm-lock.yaml` updates.

- [ ] **Step 2: Add shared types**

Extend `frontend/src/types.ts`:

```ts
export interface Camera {
  id: string;
  name: string;
  url: string;
}

export interface HealthError {
  timestamp: string;
  level: string;
  logger?: string;
  message: string;
}

export interface HealthStatus {
  cpu_percent: number | null;
  memory_percent: number | null;
  process_memory_mb: number | null;
  cpu_temp_c: number | null;
  disk_free_gb: number | null;
  disk_total_gb: number | null;
  backend_uptime_seconds: number;
  audio_available: boolean;
  last_recording_time: string | null;
  recent_errors: HealthError[];
}

export interface Status {
  mode: string;
  viewer_count: number;
  recording_count: number;
  health?: HealthStatus;
}

export interface RecordingsResponse {
  recordings: Recording[];
  has_more: boolean;
}

export interface BackendSettings {
  motion_detection_enabled: boolean;
  motion_threshold: number;
  motion_min_area: number;
  recording_duration: number;
  pre_record_seconds: number;
  retention_days: number;
  notifications_enabled: boolean;
  ntfy_topic: string;
  notification_cooldown: number;
  exposure_value: number;
}
```

Keep the existing `Recording`, detection, and box interfaces in the same file.

- [ ] **Step 3: Create request helper**

Create `frontend/src/api/client.ts`:

```ts
export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

export function buildUrl(baseUrl: string, path: string, params?: URLSearchParams): string {
  const normalizedBase = baseUrl.replace(/\/$/, "");
  const query = params?.toString();
  return `${normalizedBase}${path}${query ? `?${query}` : ""}`;
}

export async function requestJson<T>(
  baseUrl: string,
  path: string,
  init?: RequestInit,
  params?: URLSearchParams,
): Promise<T> {
  const response = await fetch(buildUrl(baseUrl, path, params), {
    ...init,
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });

  const contentType = response.headers.get("content-type") ?? "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();

  if (!response.ok) {
    const message =
      typeof payload === "object" && payload && "error" in payload
        ? String((payload as { error: unknown }).error)
        : `Request failed with status ${response.status}`;
    throw new ApiError(message, response.status, payload);
  }

  return payload as T;
}
```

- [ ] **Step 4: Create API endpoint functions**

Create `frontend/src/api/cameraApi.ts`:

```ts
import { buildUrl, requestJson } from "./client";
import {
  BackendSettings,
  Camera,
  DetectionResult,
  RecordingsResponse,
  Status,
} from "../types";

export interface RecordingFilters {
  limit?: number;
  before?: string;
  after?: string;
  subject?: "human" | "cat";
}

export function patchLocalCameraUrls(cameras: Camera[], localBase: string): Camera[] {
  return cameras.map((camera) => (camera.url === "" ? { ...camera, url: localBase } : camera));
}

export async function getCameras(localBase: string): Promise<Camera[]> {
  const cameras = await requestJson<Camera[]>(localBase, "/cameras");
  return patchLocalCameraUrls(cameras, localBase);
}

export function getStatus(baseUrl: string): Promise<Status> {
  return requestJson<Status>(baseUrl, "/status");
}

export function getRecordings(baseUrl: string, filters: RecordingFilters): Promise<RecordingsResponse> {
  const params = new URLSearchParams({ limit: String(filters.limit ?? 20) });
  if (filters.before) params.set("before", filters.before);
  if (filters.after) params.set("after", filters.after);
  if (filters.subject) params.set("subject", filters.subject);
  return requestJson<RecordingsResponse>(baseUrl, "/recordings", undefined, params);
}

export function deleteRecordings(baseUrl: string, ids: string[]): Promise<{ deleted: string[] }> {
  return requestJson(baseUrl, "/recordings", {
    method: "DELETE",
    body: JSON.stringify(ids),
  });
}

export function startRecording(baseUrl: string): Promise<{ status: string }> {
  return requestJson(baseUrl, "/recordings/start", { method: "POST" });
}

export function getRecordingDetections(baseUrl: string, recordingId: string): Promise<DetectionResult | null> {
  return requestJson<DetectionResult>(baseUrl, `/recordings/${recordingId}/detections`).catch((error) => {
    if (error instanceof Error && "status" in error && (error as { status: number }).status === 404) {
      return null;
    }
    throw error;
  });
}

export function getSettings(baseUrl: string): Promise<BackendSettings> {
  return requestJson<BackendSettings>(baseUrl, "/settings");
}

export function updateSettings(baseUrl: string, settings: BackendSettings): Promise<BackendSettings> {
  return requestJson<BackendSettings>(baseUrl, "/settings", {
    method: "PATCH",
    body: JSON.stringify(settings),
  });
}

export function stopStream(baseUrl: string): Promise<{ status: string }> {
  return requestJson(baseUrl, "/stream/stop", { method: "POST" });
}
```

- [ ] **Step 5: Create media URL builders**

Create `frontend/src/api/mediaUrls.ts`:

```ts
import { buildUrl } from "./client";

export function streamUrl(baseUrl: string, streamKey: number): string {
  return buildUrl(baseUrl, "/stream", new URLSearchParams({ t: String(streamKey) }));
}

export function stopStreamUrl(baseUrl: string): string {
  return buildUrl(baseUrl, "/stream/stop");
}

export function snapshotUrl(baseUrl: string): string {
  return buildUrl(baseUrl, "/snapshot");
}

export function recordingVideoUrl(baseUrl: string, recordingId: string): string {
  return buildUrl(baseUrl, `/recordings/${recordingId}`);
}

export function recordingThumbnailUrl(baseUrl: string, recordingId: string): string {
  return buildUrl(baseUrl, `/recordings/${recordingId}/thumbnail`);
}

export function detectionFrameUrl(baseUrl: string, recordingId: string, filename: string): string {
  return buildUrl(baseUrl, `/recordings/${recordingId}/frames/${filename}`);
}
```

- [ ] **Step 6: Create query keys**

Create `frontend/src/api/queryKeys.ts`:

```ts
import { RecordingFilters } from "./cameraApi";

export const queryKeys = {
  cameras: (localBase: string) => ["cameras", localBase] as const,
  status: (baseUrl: string) => ["status", baseUrl] as const,
  recordings: (baseUrl: string, filters: RecordingFilters) => ["recordings", baseUrl, filters] as const,
  settings: (baseUrl: string) => ["settings", baseUrl] as const,
  detections: (baseUrl: string, recordingId: string) => ["detections", baseUrl, recordingId] as const,
};
```

- [ ] **Step 7: Add QueryClientProvider**

Modify `frontend/src/main.tsx`:

```tsx
import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </React.StrictMode>
);
```

- [ ] **Step 8: Build frontend to verify foundation**

Run: `cd frontend && pnpm run build`

Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add frontend/package.json frontend/pnpm-lock.yaml frontend/src/main.tsx frontend/src/api frontend/src/types.ts
git commit -m "feat: add frontend api client foundation"
```

## Task 4: Add Resource Hooks

**Files:**
- Create: `frontend/src/hooks/useCameraRegistry.ts`
- Create: `frontend/src/hooks/useStatus.ts`
- Create: `frontend/src/hooks/useRecordingDetections.ts`
- Create: `frontend/src/hooks/useSettings.ts`
- Create: `frontend/src/hooks/useRecordings.ts`

- [ ] **Step 1: Create camera registry hook**

Create `frontend/src/hooks/useCameraRegistry.ts`:

```ts
import { useQuery } from "@tanstack/react-query";
import { getCameras } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";

export function useCameraRegistry(localBase: string) {
  return useQuery({
    queryKey: queryKeys.cameras(localBase),
    queryFn: () => getCameras(localBase),
    staleTime: 60_000,
  });
}
```

- [ ] **Step 2: Create status hook**

Create `frontend/src/hooks/useStatus.ts`:

```ts
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getStatus, startRecording } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";

export function useStatus(baseUrl: string, pollMs = 2000, enabled = true) {
  return useQuery({
    queryKey: queryKeys.status(baseUrl),
    queryFn: () => getStatus(baseUrl),
    enabled,
    refetchInterval: enabled ? pollMs : false,
  });
}

export function useStartRecording(baseUrl: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => startRecording(baseUrl),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.status(baseUrl) });
    },
  });
}
```

- [ ] **Step 3: Create detection hook**

Create `frontend/src/hooks/useRecordingDetections.ts`:

```ts
import { useQuery } from "@tanstack/react-query";
import { getRecordingDetections } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";

export function useRecordingDetections(baseUrl: string, recordingId?: string) {
  return useQuery({
    queryKey: recordingId ? queryKeys.detections(baseUrl, recordingId) : ["detections", baseUrl, "none"],
    queryFn: () => getRecordingDetections(baseUrl, recordingId!),
    enabled: !!recordingId,
  });
}
```

- [ ] **Step 4: Create settings hook**

Create `frontend/src/hooks/useSettings.ts`:

```ts
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSettings, updateSettings } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import { BackendSettings } from "../types";

export function useSettings(baseUrl: string) {
  return useQuery({
    queryKey: queryKeys.settings(baseUrl),
    queryFn: () => getSettings(baseUrl),
  });
}

export function useUpdateSettings(baseUrl: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (settings: BackendSettings) => updateSettings(baseUrl, settings),
    onSuccess: (settings) => {
      queryClient.setQueryData(queryKeys.settings(baseUrl), settings);
    },
  });
}
```

- [ ] **Step 5: Create recordings hook**

Create `frontend/src/hooks/useRecordings.ts`:

```ts
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { deleteRecordings, getRecordings, RecordingFilters } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import { Recording } from "../types";

export function useRecordings(baseUrl: string, filters: RecordingFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.recordings(baseUrl, filters),
    queryFn: ({ pageParam }) =>
      getRecordings(baseUrl, {
        ...filters,
        before: pageParam ?? filters.before,
      }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => {
      if (!lastPage.has_more || lastPage.recordings.length === 0) return undefined;
      return lastPage.recordings[lastPage.recordings.length - 1].timestamp;
    },
    refetchInterval: 30_000,
  });
}

export function flattenRecordings(pages: { recordings: Recording[] }[] | undefined): Recording[] {
  return pages?.flatMap((page) => page.recordings) ?? [];
}

export function useDeleteRecordings(baseUrl: string, filters: RecordingFilters) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => deleteRecordings(baseUrl, ids),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.recordings(baseUrl, filters) });
    },
  });
}
```

- [ ] **Step 6: Build frontend to verify hooks compile**

Run: `cd frontend && pnpm run build`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/hooks
git commit -m "feat: add camera api resource hooks"
```

## Task 5: Migrate Existing Components To API Hooks

**Files:**
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/components/LiveFeed.tsx`
- Modify: `frontend/src/components/RecordingList.tsx`
- Modify: `frontend/src/components/SettingsModal.tsx`

- [ ] **Step 1: Migrate camera registry and detections in `App.tsx`**

Replace the `fetch(`${LOCAL_BASE}/cameras`)` effect with `useCameraRegistry(LOCAL_BASE)`. Keep fallback behavior for failures, but do not select the single-camera fallback while the registry query is still loading:

```tsx
const camerasQuery = useCameraRegistry(LOCAL_BASE);

useEffect(() => {
  if (camerasQuery.data && camerasQuery.data.length > 0) {
    setCameras(camerasQuery.data);
    setActiveCamera((current) => current ?? camerasQuery.data[0]);
    return;
  }
  if (camerasQuery.isError) {
    const fallback = { id: "local", name: "Camera", url: LOCAL_BASE };
    setCameras([fallback]);
    setActiveCamera((current) => current ?? fallback);
  }
}, [camerasQuery.data, camerasQuery.isError]);
```

Replace the selected-recording detection effect with:

```tsx
const { data: detectionResult = null } = useRecordingDetections(
  baseUrl,
  selectedRecording?.id,
);
```

Remove the old `detectionResult` state and fetch effect.

- [ ] **Step 2: Migrate `LiveFeed.tsx`**

Use the status and start-recording hooks:

```tsx
const { data: status, error: statusError, refetch: fetchStatus } = useStatus(baseUrl, 2000, true);
const startRecording = useStartRecording(baseUrl);
const error = statusError ? "Failed to connect to camera" : null;
```

Replace manual recording handler:

```tsx
const handleStartRecording = async () => {
  try {
    await startRecording.mutateAsync();
    await fetchStatus();
  } catch (err) {
    console.error("Start recording failed:", err);
  }
};
```

Replace stream/snapshot URLs with helpers:

```tsx
imgRef.current.src = "";
stopStream(baseUrl).catch(() => {});
const res = await fetch(snapshotUrl(baseUrl));
src={streamUrl(baseUrl, streamKey)}
navigator.sendBeacon(stopStreamUrl(baseUrl));
```

Use `startRecording.isPending` in place of local `recordingStarting`.

- [ ] **Step 3: Migrate `SettingsModal.tsx`**

Replace local `BackendSettings` interface with import from `../types`. Use `useSettings` and `useUpdateSettings`.

Keep a local editable copy:

```tsx
const { data, error: loadError } = useSettings(baseUrl);
const updateSettings = useUpdateSettings(baseUrl);

useEffect(() => {
  if (data) setSettings(data);
}, [data]);
```

Save through mutation:

```tsx
try {
  await updateSettings.mutateAsync(settings);
  onStreamTimeoutChange(localStreamTimeout);
  onClose();
} catch (err) {
  if (err instanceof ApiError && err.status === 422) {
    const payload = err.payload as { errors?: Record<string, string> };
    setError(Object.values(payload.errors ?? {}).join(", ") || "Validation error");
  } else {
    setError("Failed to save settings");
  }
}
```

- [ ] **Step 4: Migrate `RecordingList.tsx`**

Convert filters to API filter values:

```tsx
const apiFilters = {
  limit: 20,
  after: filterFrom ? filterFrom.replace("T", " ") : undefined,
  before: filterTo ? filterTo.replace("T", " ") : undefined,
  subject: subjectFilter === "all" ? undefined : subjectFilter,
};
```

Use hook results:

```tsx
const recordingsQuery = useRecordings(baseUrl, apiFilters);
const deleteMutation = useDeleteRecordings(baseUrl, apiFilters);
const recordings = flattenRecordings(recordingsQuery.data?.pages);
const loading = recordingsQuery.isLoading;
const refreshing = recordingsQuery.isFetching && !recordingsQuery.isFetchingNextPage;
const loadingMore = recordingsQuery.isFetchingNextPage;
const hasMore = recordingsQuery.hasNextPage ?? false;
```

Replace infinite-scroll load:

```tsx
if (entries[0].isIntersecting && hasMore && !loadingMore) {
  recordingsQuery.fetchNextPage();
}
```

Replace delete:

```tsx
await deleteMutation.mutateAsync(Array.from(selected));
setSelected(new Set());
setEditing(false);
```

Use `recordingThumbnailUrl(baseUrl, rec.id)` for thumbnails.

- [ ] **Step 5: Confirm no raw JSON fetches remain**

Run: `rg -n 'fetch\\(' frontend/src`

Expected: only non-JSON media fetches remain, such as snapshot download in `LiveFeed.tsx`. If JSON fetches remain, move them into API functions or hooks.

- [ ] **Step 6: Build frontend**

Run: `cd frontend && pnpm run build`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/App.tsx frontend/src/components/LiveFeed.tsx frontend/src/components/RecordingList.tsx frontend/src/components/SettingsModal.tsx
git commit -m "refactor: use shared frontend api hooks"
```

## Task 6: Add Health Modal UI

**Files:**
- Create: `frontend/src/components/HealthModal.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/index.css`

- [ ] **Step 1: Create `HealthModal.tsx`**

Create `frontend/src/components/HealthModal.tsx`:

```tsx
import { Status } from "../types";
import { useStatus } from "../hooks/useStatus";

interface Props {
  baseUrl: string;
  onClose: () => void;
}

function formatPercent(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)}%`;
}

function formatGb(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)} GB`;
}

function formatMb(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)} MB`;
}

function formatTemp(value: number | null | undefined): string {
  return value == null ? "Unavailable" : `${value.toFixed(1)} C`;
}

function formatUptime(seconds: number | undefined): string {
  if (seconds == null) return "Unknown";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function StatCard({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="health-stat-card">
      <span>{label}</span>
      <strong>{value}</strong>
      {detail && <small>{detail}</small>}
    </div>
  );
}

function HealthModal({ baseUrl, onClose }: Props) {
  const { data: status, error, isLoading, dataUpdatedAt } = useStatus(baseUrl, 5000, true);
  const typedStatus = status as Status | undefined;
  const health = typedStatus?.health;
  const updated = dataUpdatedAt ? new Date(dataUpdatedAt).toLocaleTimeString() : "Never";

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal health-modal" onClick={(event) => event.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title-group">
            <h3>Camera Health</h3>
            <span>Updated {updated}</span>
          </div>
          <button onClick={onClose}>&#x2715;</button>
        </div>
        <div className="health-body">
          {error && <div className="health-error">Failed to load camera health</div>}
          {isLoading && !health ? (
            <div className="health-empty">Loading...</div>
          ) : (
            <>
              <div className="health-stat-grid">
                <StatCard label="Memory" value={formatPercent(health?.memory_percent)} detail={`${formatMb(health?.process_memory_mb)} app`} />
                <StatCard label="CPU" value={formatPercent(health?.cpu_percent)} />
                <StatCard label="Temp" value={formatTemp(health?.cpu_temp_c)} />
                <StatCard label="Disk Avail" value={formatGb(health?.disk_free_gb)} detail={`${formatGb(health?.disk_total_gb)} total`} />
              </div>

              <div className="health-sections">
                <section className="health-section">
                  <div className="health-section-header">
                    <h4>Camera</h4>
                    <span className={`health-mode health-mode-${typedStatus?.mode ?? "unknown"}`}>
                      {typedStatus?.mode ?? "unknown"}
                    </span>
                  </div>
                  <dl className="health-detail-grid">
                    <div><dt>Viewers</dt><dd>{typedStatus?.viewer_count ?? "Unknown"}</dd></div>
                    <div><dt>Audio</dt><dd>{health?.audio_available ? "Available" : "Unavailable"}</dd></div>
                    <div><dt>Uptime</dt><dd>{formatUptime(health?.backend_uptime_seconds)}</dd></div>
                    <div><dt>Last Recording</dt><dd>{health?.last_recording_time ?? "None"}</dd></div>
                  </dl>
                </section>

                <section className="health-section">
                  <h4>Recent Errors</h4>
                  {health?.recent_errors?.length ? (
                    <ul className="health-error-list">
                      {health.recent_errors.map((item) => (
                        <li key={`${item.timestamp}-${item.message}`}>
                          <span>{item.level}</span>
                          <strong>{item.message}</strong>
                          <small>{item.timestamp}</small>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="health-empty">No recent warnings or errors</p>
                  )}
                </section>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default HealthModal;
```

- [ ] **Step 2: Add modal state and button in `App.tsx`**

Add import:

```tsx
import HealthModal from "./components/HealthModal";
```

Add state:

```tsx
const [showHealth, setShowHealth] = useState(false);
```

Add header button before settings:

```tsx
<button className="stats-button" onClick={() => setShowHealth(true)}>Stats</button>
```

Render modal:

```tsx
{showHealth && (
  <HealthModal
    baseUrl={baseUrl}
    onClose={() => setShowHealth(false)}
  />
)}
```

- [ ] **Step 3: Add CSS**

Add to `frontend/src/index.css`:

```css
.stats-button {
  padding: 0.4rem 0.75rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--btn-color-muted);
  background: var(--btn-bg);
  border: 1px solid var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.stats-button:hover {
  color: var(--btn-color);
  background: var(--btn-bg-hover);
  border-color: var(--btn-border-color-hover);
}

.health-modal {
  max-width: 780px;
}

.health-body {
  padding: 1rem;
  display: grid;
  gap: 1rem;
}

.health-stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.75rem;
}

.health-stat-card,
.health-section {
  background: rgba(10, 13, 12, 0.42);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.85rem;
}

.health-stat-card span,
.health-detail-grid dt,
.health-stat-card small,
.health-error-list small {
  color: var(--text-muted);
  font-size: 0.76rem;
}

.health-stat-card strong {
  display: block;
  margin-top: 0.35rem;
  font-size: 1.35rem;
}

.health-sections {
  display: grid;
  grid-template-columns: 1.1fr 0.9fr;
  gap: 0.85rem;
}

.health-section-header {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  align-items: center;
  margin-bottom: 0.75rem;
}

.health-detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}

.health-detail-grid dd {
  margin-top: 0.2rem;
}

.health-mode {
  text-transform: capitalize;
  color: var(--accent);
  font-size: var(--font-size-sm);
}

.health-error-list {
  list-style: none;
  display: grid;
  gap: 0.6rem;
}

.health-error-list li {
  border-left: 3px solid var(--warning);
  padding-left: 0.65rem;
}

.health-error-list span {
  display: block;
  color: var(--warning);
  font-size: 0.72rem;
}

.health-empty,
.health-error {
  color: var(--text-muted);
}

.health-error {
  color: var(--error);
}

@media (max-width: 768px) {
  .health-stat-grid,
  .health-sections {
    grid-template-columns: 1fr;
  }
}
```

- [ ] **Step 4: Build frontend**

Run: `cd frontend && pnpm run build`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/App.tsx frontend/src/components/HealthModal.tsx frontend/src/index.css
git commit -m "feat: add camera health modal"
```

## Task 7: End-To-End Verification

**Files:**
- No code changes expected unless verification finds issues.

- [ ] **Step 1: Run backend test suite**

Run: `cd backend && uv run pytest -v`

Expected: PASS.

- [ ] **Step 2: Run frontend build**

Run: `cd frontend && pnpm run build`

Expected: PASS.

- [ ] **Step 3: Search for scattered JSON fetches**

Run: `rg -n 'fetch\\(' frontend/src`

Expected: no direct JSON API fetches in components. Snapshot/media fetches are acceptable and should be explained in the final summary.

- [ ] **Step 4: Start app for manual browser verification**

Run: `make run-no-build`

Expected: backend starts on `http://localhost:8000`.

- [ ] **Step 5: Verify in browser**

Open `http://localhost:8000` and check:

- Header shows `Stats`.
- `Stats` opens `Camera Health`.
- The modal shows Memory, CPU, Temp, Disk Avail.
- The modal shows mode, viewers, audio, uptime, last recording, and recent errors.
- Closing the modal returns to the existing camera UI.
- Live feed controls still work.
- Settings modal still loads and saves.
- Recording list still loads, filters, paginates, and deletes.

- [ ] **Step 6: Commit verification fixes if needed**

If verification required code changes:

```bash
git add <changed files>
git commit -m "fix: polish health dashboard verification issues"
```

If no changes were required, do not create an empty commit.
