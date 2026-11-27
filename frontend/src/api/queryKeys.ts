import type { RecordingFilters } from "./cameraApi";

export const queryKeys = {
  cameras: (localBase: string) => ["cameras", localBase] as const,
  status: (baseUrl: string) => ["status", baseUrl] as const,
  resourceSummary: (baseUrl: string, hours: number) =>
    ["resource-summary", baseUrl, hours] as const,
  dailyResourceReport: (baseUrl: string) =>
    ["daily-resource-report", baseUrl] as const,
  recordingsAll: ["recordings"] as const,
  recordingsRoot: (baseUrl: string) => ["recordings", baseUrl] as const,
  recordings: (baseUrl: string, filters: RecordingFilters = {}) =>
    ["recordings", baseUrl, filters] as const,
  lastCatSighting: (baseUrl: string) =>
    ["recordings", baseUrl, "last-cat"] as const,
  settings: (baseUrl: string) => ["settings", baseUrl] as const,
  detections: (baseUrl: string, recordingId: string) =>
    ["detections", baseUrl, recordingId] as const,
};
