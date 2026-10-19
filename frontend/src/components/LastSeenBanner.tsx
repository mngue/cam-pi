import { useState } from "react";
import { Cat, Play } from "lucide-react";
import { recordingThumbnailUrl } from "../api/mediaUrls";
import {
  type CatSighting,
  useLatestCatSighting,
} from "../hooks/useLastCatSighting";
import { Camera } from "../types";
import ClipPlaybackModal from "./ClipPlaybackModal";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { formatTimeAgo, parseTimestamp } from "@/lib/format";

function clockTime(timestamp: string): string {
  return parseTimestamp(timestamp).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
}

// The newest cat clip across every camera, above the dashboard grid. The time
// is the clip's start (motion trigger), which is as precise as a 30s clip
// with pre-roll can honestly claim.
export default function LastSeenBanner({ cameras }: { cameras: Camera[] }) {
  const { sighting, isPending } = useLatestCatSighting(cameras);
  // Holds the sighting that was clicked, not a flag: a newer sighting landing
  // on the next poll must not swap the clip out from under the player.
  const [opened, setOpened] = useState<CatSighting | null>(null);

  if (isPending) {
    return <Skeleton className="h-20 rounded-xl" />;
  }
  if (!sighting) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Cat className="size-4" />
        No cat sightings yet
      </p>
    );
  }

  const { camera, recording } = sighting;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpened(sighting)}
        className="group/seen w-full rounded-xl text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Card className="flex-row items-center gap-4 p-3 transition-shadow group-hover/seen:shadow-lg group-hover/seen:shadow-primary/10 group-hover/seen:ring-primary/50">
          <span className="aspect-video w-28 shrink-0 overflow-hidden rounded-md bg-muted">
            {recording.has_thumbnail && (
              <img
                src={recordingThumbnailUrl(
                  camera.url,
                  recording.id,
                  recording.analyzed,
                )}
                alt=""
                decoding="async"
                className="size-full object-cover"
              />
            )}
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-1">
            <span className="flex items-center gap-2 font-medium">
              <Cat className="size-4 shrink-0 text-primary" />
              Last seen {formatTimeAgo(recording.timestamp)}
            </span>
            <span className="truncate text-xs text-muted-foreground">
              {camera.name} · {clockTime(recording.timestamp)}
            </span>
          </span>
          <Play className="mr-2 size-5 shrink-0 text-muted-foreground transition-colors group-hover/seen:text-primary" />
        </Card>
      </button>
      {opened && (
        <ClipPlaybackModal
          key={opened.recording.id}
          recording={{ ...opened.recording, camera_id: opened.camera.id }}
          baseUrl={opened.camera.url}
          onClose={() => setOpened(null)}
        />
      )}
    </>
  );
}
