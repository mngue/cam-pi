import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { deleteRecordings, getRecordings } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import type { RecordingFilters } from "../api/cameraApi";
import type { Recording } from "../types";

export function useRecordings(baseUrl: string, filters: RecordingFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.recordings(baseUrl, filters),
    queryFn: ({ pageParam }) =>
      getRecordings(baseUrl, {
        ...filters,
        before: (pageParam as string | undefined) ?? filters.before,
      }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => {
      if (!lastPage.has_more || lastPage.recordings.length === 0)
        return undefined;
      return lastPage.recordings[lastPage.recordings.length - 1].timestamp;
    },
    refetchInterval: 30_000,
  });
}

export function flattenRecordings(
  pages: { recordings: Recording[] }[] | undefined,
): Recording[] {
  return pages?.flatMap((page) => page.recordings) ?? [];
}

export function useDeleteRecordings(
  baseUrl: string,
  filters: RecordingFilters,
) {
  void filters;
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => deleteRecordings(baseUrl, ids),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.recordingsRoot(baseUrl),
      });
    },
  });
}
