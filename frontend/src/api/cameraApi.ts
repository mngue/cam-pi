import { ApiError, requestJson } from "./client";
import type {
  BackendSettings,
  Camera,
  DailyResourceReport,
  DetectionResult,
  Recording,
  RecordingsResponse,
  ResourceSummary,
  Status,
} from "../types";

export interface RecordingFilters {
  limit?: number;
  before?: string;
  after?: string;
  subject?: "human" | "cat";
  saved?: boolean;
  // The archive's keyset cursor; a Pi ignores it.
  cursor?: string;
}

function recordingSearchParams(filters: RecordingFilters = {}): string {
  const params = new URLSearchParams();
  if (filters.limit !== undefined) params.set("limit", String(filters.limit));
  if (filters.cursor) params.set("cursor", filters.cursor);
  if (filters.before) params.set("before", filters.before);
  if (filters.after) params.set("after", filters.after);
  if (filters.subject) params.set("subject", filters.subject);
  if (filters.saved !== undefined) params.set("saved", String(filters.saved));
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function patchLocalCameraUrls(
  cameras: Camera[],
  localBase: string,
): Camera[] {
  return cameras.map((camera) =>
    camera.url === "" ? { ...camera, url: localBase } : camera,
  );
}

export async function getCameras(localBase: string): Promise<Camera[]> {
  const cameras = await requestJson<Camera[]>(localBase, "/cameras");
  return patchLocalCameraUrls(cameras, localBase);
}

export function getStatus(baseUrl: string): Promise<Status> {
  return requestJson<Status>(baseUrl, "/status");
}

export function getResourceSummary(
  baseUrl: string,
  hours = 24,
): Promise<ResourceSummary> {
  return requestJson<ResourceSummary>(
    baseUrl,
    `/resources/summary?hours=${hours}`,
  );
}

export function getDailyResourceReport(
  baseUrl: string,
  date?: string,
): Promise<DailyResourceReport> {
  const query = date ? `?date=${encodeURIComponent(date)}` : "";
  return requestJson<DailyResourceReport>(
    baseUrl,
    `/resources/daily-report${query}`,
  );
}

export function getRecordings(
  baseUrl: string,
  filters: RecordingFilters = {},
): Promise<RecordingsResponse> {
  return requestJson<RecordingsResponse>(
    baseUrl,
    `/recordings${recordingSearchParams(filters)}`,
  );
}

export function deleteRecordings(
  baseUrl: string,
  ids: string[],
): Promise<{ deleted: string[]; skipped: string[] }> {
  return requestJson<{ deleted: string[]; skipped: string[] }>(
    baseUrl,
    "/recordings",
    { method: "DELETE", body: ids },
  );
}

export function setRecordingSaved(
  baseUrl: string,
  recordingId: string,
  saved: boolean,
): Promise<Recording> {
  return requestJson<Recording>(
    baseUrl,
    `/recordings/${encodeURIComponent(recordingId)}/saved`,
    { method: "POST", body: { saved } },
  );
}

export function startRecording(baseUrl: string): Promise<{ status: string }> {
  return requestJson<{ status: string }>(baseUrl, "/recordings/start", {
    method: "POST",
  });
}

export async function getRecordingDetections(
  baseUrl: string,
  recordingId: string,
): Promise<DetectionResult | null> {
  try {
    return await requestJson<DetectionResult>(
      baseUrl,
      `/recordings/${encodeURIComponent(recordingId)}/detections`,
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function getSettings(baseUrl: string): Promise<BackendSettings> {
  return requestJson<BackendSettings>(baseUrl, "/settings");
}

export function updateSettings(
  baseUrl: string,
  settings: Partial<BackendSettings>,
): Promise<BackendSettings> {
  return requestJson<BackendSettings>(baseUrl, "/settings", {
    method: "PATCH",
    body: settings,
  });
}

export function stopStream(baseUrl: string): Promise<{ status: string }> {
  return requestJson<{ status: string }>(baseUrl, "/stream/stop", {
    method: "POST",
  });
}
