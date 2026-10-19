import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  deleteRecordings,
  getRecordings,
  setRecordingSaved,
} from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import type { RecordingFilters } from "../api/cameraApi";
import type { Recording, RecordingsResponse } from "../types";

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

// The recordings cache holds two shapes under one key prefix: the list's
// infinite pages and the plain response behind the last-cat sighting.
function patchSaved(data: unknown, id: string, saved: boolean): unknown {
  const patch = (recordings: Recording[]) =>
    recordings.map((r) => (r.id === id ? { ...r, saved } : r));
  if (data && typeof data === "object") {
    if ("pages" in data) {
      const infinite = data as { pages: RecordingsResponse[] };
      return {
        ...infinite,
        pages: infinite.pages.map((page) => ({
          ...page,
          recordings: patch(page.recordings),
        })),
      };
    }
    if ("recordings" in data) {
      const plain = data as RecordingsResponse;
      return { ...plain, recordings: patch(plain.recordings) };
    }
  }
  return data;
}

export function useSetRecordingSaved(baseUrl: string) {
  const queryClient = useQueryClient();
  const queryKey = queryKeys.recordingsRoot(baseUrl);
  return useMutation({
    mutationFn: ({ id, saved }: { id: string; saved: boolean }) =>
      setRecordingSaved(baseUrl, id, saved),
    // Flip the star immediately; roll back if the request fails.
    onMutate: async ({ id, saved }) => {
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueriesData({ queryKey });
      queryClient.setQueriesData({ queryKey }, (data) =>
        patchSaved(data, id, saved),
      );
      return { previous };
    },
    onError: (_error, _variables, context) => {
      context?.previous.forEach(([key, data]) =>
        queryClient.setQueryData(key, data),
      );
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey });
    },
  });
}
