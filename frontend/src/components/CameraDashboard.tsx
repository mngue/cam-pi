import { useState } from "react";
import { Cat, ChevronRight, Play, Video } from "lucide-react";
import { recordingThumbnailUrl, snapshotUrl } from "../api/mediaUrls";
import { cameraHref } from "../hooks/useHashRoute";
import { useLastCatSighting } from "../hooks/useLastCatSighting";
import { flattenRecordings, useRecordings } from "../hooks/useRecordings";
import { useStatus } from "../hooks/useStatus";
import { Camera } from "../types";
import LastSeenBanner from "./LastSeenBanner";
import { SubjectBadge } from "./SubjectBadge";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { formatTimeAgo } from "@/lib/format";
import { STATUS_DOT } from "@/lib/status";
import { cn } from "@/lib/utils";

const GRID = "grid gap-4 sm:grid-cols-2 lg:grid-cols-3";

function CardImage({ src }: { src: string | null }) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  if (!src || failedSrc === src) {
    return (
      <span className="flex size-full items-center justify-center bg-muted">
        <Video className="size-8 text-muted-foreground" />
      </span>
    );
  }
  return (
    <img
      src={src}
      alt=""
      decoding="async"
      onError={() => setFailedSrc(src)}
      className="size-full object-cover transition-transform duration-300 group-hover/cam:scale-[1.03]"
    />
  );
}

function CameraCard({ camera }: { camera: Camera }) {
  // Only the newest clip: its small thumbnail is cached immutably, so the
  // dashboard costs the Pi nothing beyond one tiny list query per camera.
  const recordingsQuery = useRecordings(camera.url, { limit: 1 });
  const latest = flattenRecordings(recordingsQuery.data?.pages)[0];
  const lastCatQuery = useLastCatSighting(camera.url);
  const lastCat = lastCatQuery.data;
  const statusQuery = useStatus(camera.url, 10_000);
  const mode = statusQuery.data?.mode;
  const offline = statusQuery.isError;

  // A camera with no clips yet falls back to a single still, never to the
  // MJPEG stream: the dashboard must not wake a stream just to be glanced at.
  let imageSrc: string | null = null;
  if (latest?.has_thumbnail) {
    imageSrc = recordingThumbnailUrl(camera.url, latest.id, latest.analyzed);
  } else if (recordingsQuery.isSuccess && !offline) {
    imageSrc = snapshotUrl(camera.url);
  }

  return (
    <a
      href={cameraHref(camera.id)}
      className="group/cam rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <Card className="gap-0 py-0 transition-shadow group-hover/cam:shadow-lg group-hover/cam:shadow-primary/10 group-hover/cam:ring-primary/50">
        <div className="relative aspect-video overflow-hidden bg-muted">
          {recordingsQuery.isPending ? (
            <Skeleton className="size-full rounded-none" />
          ) : (
            <CardImage src={imageSrc} />
          )}
          <span className="absolute inset-0 flex items-center justify-center bg-black/30 opacity-0 transition-opacity group-hover/cam:opacity-100 group-focus-visible/cam:opacity-100">
            <span className="flex items-center gap-1.5 rounded-full bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow">
              <Play className="size-4 fill-current" />
              View camera
            </span>
          </span>
          {latest && (latest.has_cat || latest.has_human) && (
            <span className="absolute top-2 left-2 flex gap-1">
              {latest.has_cat && <SubjectBadge subject="cat" />}
              {latest.has_human && <SubjectBadge subject="human" />}
            </span>
          )}
        </div>
        <div className="flex items-center gap-3 p-4">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <span className="truncate font-medium">{camera.name}</span>
            <span className="flex items-center gap-2 text-xs text-muted-foreground">
              <span
                className={cn(
                  "size-2 shrink-0 rounded-full",
                  offline
                    ? "bg-destructive"
                    : mode
                      ? STATUS_DOT[mode]
                      : "bg-muted-foreground/40",
                )}
              />
              <span className="capitalize">
                {offline ? "offline" : (mode ?? "connecting…")}
              </span>
              <span aria-hidden>·</span>
              <span className="truncate">
                {latest
                  ? `Last motion ${formatTimeAgo(latest.timestamp)}`
                  : recordingsQuery.isSuccess
                    ? "No recordings yet"
                    : "…"}
              </span>
            </span>
            <span className="flex items-center gap-2 text-xs text-muted-foreground">
              <Cat className="size-3 shrink-0" />
              <span className="truncate">
                {lastCat
                  ? `Cat ${formatTimeAgo(lastCat.timestamp)}`
                  : lastCatQuery.isSuccess
                    ? "No cat yet"
                    : "…"}
              </span>
            </span>
          </div>
          <ChevronRight className="size-5 shrink-0 text-muted-foreground transition-all group-hover/cam:translate-x-0.5 group-hover/cam:text-primary" />
        </div>
      </Card>
    </a>
  );
}

// jupiter's all-cameras feed: one card that opens the interleaved list.
// No status or cat query of its own, those belong to the real cameras.
function FeedCard({ camera }: { camera: Camera }) {
  const recordingsQuery = useRecordings(camera.url, { limit: 1 });
  const latest = flattenRecordings(recordingsQuery.data?.pages)[0];
  return (
    <a href={cameraHref(camera.id)} className="group/cam block">
      <Card className="overflow-hidden transition-colors hover:border-primary/50">
        <div className="flex items-center justify-between gap-3 px-4 py-3">
          <span className="flex min-w-0 flex-col">
            <span className="truncate text-sm font-medium">{camera.name}</span>
            <span className="truncate text-xs text-muted-foreground">
              {latest
                ? `Newest from ${latest.camera_name ?? latest.camera_id}, ${formatTimeAgo(latest.timestamp)}`
                : "Every camera's clips in one list"}
            </span>
          </span>
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
        </div>
      </Card>
    </a>
  );
}

export default function CameraDashboard({
  cameras,
  feedCamera = null,
  loading,
}: {
  cameras: Camera[];
  feedCamera?: Camera | null;
  loading: boolean;
}) {
  if (loading) {
    return (
      <div className={GRID}>
        {[0, 1].map((i) => (
          <Skeleton key={i} className="aspect-[4/3] rounded-xl" />
        ))}
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <LastSeenBanner cameras={cameras} />
      {feedCamera && <FeedCard camera={feedCamera} />}
      <div className={GRID}>
        {cameras.map((camera) => (
          <CameraCard key={camera.id} camera={camera} />
        ))}
      </div>
    </div>
  );
}
