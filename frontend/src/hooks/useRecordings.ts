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

type PageParam =
  | { kind: "cursor"; value: string }
  | { kind: "before"; value: string }
  | undefined;

export function useRecordings(baseUrl: string, filters: RecordingFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.recordings(baseUrl, filters),
    // The page param is either the archive's opaque cursor or, on a Pi, the
    // last row's timestamp for `before=`. Tagged so the two can't be mixed.
    queryFn: ({ pageParam }) => {
      const param = pageParam as PageParam;
      return getRecordings(baseUrl, {
        ...filters,
        cursor: param?.kind === "cursor" ? param.value : undefined,
        before: param?.kind === "before" ? param.value : filters.before,
      });
    },
    initialPageParam: undefined as PageParam,
    getNextPageParam: (lastPage): PageParam => {
      if (!lastPage.has_more || lastPage.recordings.length === 0)
        return undefined;
      if (lastPage.next_cursor)
        return { kind: "cursor", value: lastPage.next_cursor };
      return {
        kind: "before",
        value: lastPage.recordings[lastPage.recordings.length - 1].timestamp,
      };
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
    // One batch per camera prefix: the all-cameras feed deletes each row
    // under its own camera, since ids are only unique per camera.
    mutationFn: (batches: { baseUrl: string; ids: string[] }[]) =>
      Promise.all(batches.map((b) => deleteRecordings(b.baseUrl, b.ids))),
    onSuccess: (_result, batches) => {
      // The list it was clicked in, and every camera list it touched, so
      // the feed and the per-camera views agree.
      for (const url of new Set([baseUrl, ...batches.map((b) => b.baseUrl)])) {
        queryClient.invalidateQueries({
          queryKey: queryKeys.recordingsRoot(url),
        });
      }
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
    // A row in jupiter's all-cameras feed saves under its own camera's
    // prefix, not the feed's base; the optimistic patch still targets the
    // list it was clicked in.
    mutationFn: ({
      id,
      saved,
      baseUrl: rowBaseUrl,
    }: {
      id: string;
      saved: boolean;
      baseUrl?: string;
    }) => setRecordingSaved(rowBaseUrl ?? baseUrl, id, saved),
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
