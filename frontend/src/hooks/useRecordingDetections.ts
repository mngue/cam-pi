import { useQuery } from "@tanstack/react-query";
import { getRecordingDetections } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";

export function useRecordingDetections(baseUrl: string, recordingId?: string) {
  return useQuery({
    queryKey: recordingId
      ? queryKeys.detections(baseUrl, recordingId)
      : ["detections", baseUrl, "none"],
    queryFn: () => {
      if (!recordingId) return null;
      return getRecordingDetections(baseUrl, recordingId);
    },
    enabled: !!recordingId,
  });
}
