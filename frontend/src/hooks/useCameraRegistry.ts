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
