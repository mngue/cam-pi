import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSettings, updateSettings } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import type { BackendSettings } from "../types";

export function useSettings(baseUrl: string) {
  return useQuery({
    queryKey: queryKeys.settings(baseUrl),
    queryFn: () => getSettings(baseUrl),
  });
}

export function useUpdateSettings(baseUrl: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (settings: BackendSettings) =>
      updateSettings(baseUrl, settings),
    onSuccess: (settings) => {
      queryClient.setQueryData(queryKeys.settings(baseUrl), settings);
    },
  });
}
