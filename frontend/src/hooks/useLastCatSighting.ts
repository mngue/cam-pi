import { useQueries, useQuery } from "@tanstack/react-query";
import { getRecordings } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import type { Camera, Recording } from "../types";
import { parseTimestamp } from "@/lib/format";

// A plain query rather than useRecordings: the dashboard banner needs one per
// camera via useQueries, which does not take infinite queries. Cards and the
// banner share the key, so each camera still gets one request per interval.
// The key sits under recordingsRoot, so deleting clips invalidates it too.
function lastCatSightingQuery(baseUrl: string) {
  return {
    queryKey: queryKeys.lastCatSighting(baseUrl),
    queryFn: async (): Promise<Recording | null> => {
      const page = await getRecordings(baseUrl, { subject: "cat", limit: 1 });
      return page.recordings[0] ?? null;
    },
    refetchInterval: 30_000,
  };
}

export function useLastCatSighting(baseUrl: string) {
  return useQuery(lastCatSightingQuery(baseUrl));
}

export interface CatSighting {
  camera: Camera;
  recording: Recording;
}

// The newest cat clip across every camera. Cameras that fail to answer are
// skipped, so one offline Pi does not blank the result.
export function useLatestCatSighting(cameras: Camera[]) {
  return useQueries({
    queries: cameras.map((camera) => lastCatSightingQuery(camera.url)),
    combine: (results) => {
      let latest: CatSighting | null = null;
      results.forEach((result, i) => {
        const recording = result.data;
        // Compare instants, not strings: cameras may sit in different zones.
        if (
          recording &&
          (!latest ||
            parseTimestamp(recording.timestamp) >
              parseTimestamp(latest.recording.timestamp))
        ) {
          latest = { camera: cameras[i], recording };
        }
      });
      return {
        sighting: latest as CatSighting | null,
        isPending: results.some((result) => result.isPending),
      };
    },
  });
}
