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
  analyzed?: boolean,
): string {
  // Analysis overwrites thumbnail.jpg with a better frame a few seconds after
  // the recording first appears. The URL is otherwise stable, so an already
  // open list would keep showing the blurry trigger frame until a reload.
  // Keying the version on `analyzed` changes the src exactly once, when the
  // promotion has landed.
  const version = analyzed ? "1" : "0";
  return buildUrl(
    baseUrl,
    `/recordings/${encodeURIComponent(recordingId)}/thumbnail?v=${version}`,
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
