import { buildUrl } from "./client";

export function streamUrl(baseUrl: string, streamKey: string | number): string {
  return buildUrl(
    baseUrl,
    `/stream?t=${encodeURIComponent(String(streamKey))}`,
  );
}

export function stopStreamUrl(baseUrl: string): string {
  return buildUrl(baseUrl, "/stream/stop");
}

export function snapshotUrl(baseUrl: string): string {
  return buildUrl(baseUrl, "/snapshot");
}

export function recordingVideoUrl(
  baseUrl: string,
  recordingId: string,
): string {
  return buildUrl(baseUrl, `/recordings/${encodeURIComponent(recordingId)}`);
}

export function recordingThumbnailUrl(
  baseUrl: string,
  recordingId: string,
): string {
  return buildUrl(
    baseUrl,
    `/recordings/${encodeURIComponent(recordingId)}/thumbnail`,
  );
}

export function detectionFrameUrl(
  baseUrl: string,
  recordingId: string,
  filename: string,
): string {
  return buildUrl(
    baseUrl,
    `/recordings/${encodeURIComponent(recordingId)}/frames/${encodeURIComponent(filename)}`,
  );
}
