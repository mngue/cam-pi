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
