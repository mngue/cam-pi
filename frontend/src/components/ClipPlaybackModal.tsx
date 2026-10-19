import { useState } from "react";
import { Download } from "lucide-react";
import { detectionFrameUrl, recordingVideoUrl } from "../api/mediaUrls";
import { useRecordingDetections } from "../hooks/useRecordingDetections";
import { useSetRecordingSaved } from "../hooks/useRecordings";
import type { DetectionFrame, Recording } from "../types";
import { SaveToggle } from "./SaveToggle";
import { SubjectBadge } from "./SubjectBadge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface Props {
  recording: Recording;
  baseUrl: string;
  onClose: () => void;
}

function ClipPlaybackModal({ recording, baseUrl, onClose }: Props) {
  const [previewFrame, setPreviewFrame] = useState<DetectionFrame | null>(null);
  // The detection strip is a few MB of annotated frames. Fetching it the moment
  // the modal opens puts it in a race with the video's first bytes over the
  // Pi's uplink, which is exactly the wrong trade: the strip is below the fold
  // and the video is what the user clicked. Wait until the video can play.
  // onError counts as ready too, so a clip that will not decode still shows
  // whatever the analyzer found in it. The parent keys this component on the
  // recording id, so a different recording starts over with videoReady false.
  const [videoReady, setVideoReady] = useState(false);
  const detectionsQuery = useRecordingDetections(
    baseUrl,
    videoReady ? recording.id : undefined,
  );
  const frames = detectionsQuery.data?.frames ?? [];
  // The parent holds the recording this dialog opened with, so the star keeps
  // its own copy of the flag; the mutation also updates the list behind it.
  const [saved, setSaved] = useState(recording.saved);
  const saveMutation = useSetRecordingSaved(baseUrl);
  const toggleSaved = (next: boolean) => {
    setSaved(next);
    saveMutation.mutate(
      { id: recording.id, saved: next },
      { onError: () => setSaved(!next) },
    );
  };
  const videoUrl = recordingVideoUrl(baseUrl, recording.id);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="gap-3 p-4 sm:max-w-4xl"
        aria-describedby={undefined}
      >
        <DialogHeader className="flex-row items-center gap-2 pr-8">
          <DialogTitle className="truncate">
            {formatDateTime(recording.timestamp)}
          </DialogTitle>
          <Button variant="ghost" size="icon-sm" asChild>
            <a
              href={videoUrl}
              download
              title="Download"
              aria-label="Download recording"
            >
              <Download />
            </a>
          </Button>
          <SaveToggle saved={saved} onToggle={toggleSaved} />
        </DialogHeader>
        <video
          src={videoUrl}
          controls
          autoPlay
          className="max-h-[40vh] w-full rounded-md bg-black sm:max-h-[70vh]"
          onCanPlay={() => setVideoReady(true)}
          onError={() => setVideoReady(true)}
        />
        {frames.length > 0 && (
          <section className="min-w-0 space-y-2">
            <h4 className="text-xs font-medium tracking-wider text-muted-foreground uppercase">
              Detections
            </h4>
            <div className="flex gap-2 overflow-x-auto pb-2">
              {frames.map((frame) => {
                const classes = new Set(frame.detections.map((d) => d.class));
                const tooltip = frame.detections
                  .map(
                    (d) =>
                      `${d.class === "person" ? "Human" : "Cat"} ${Math.round(d.confidence * 100)}%`,
                  )
                  .join("  ");
                return (
                  <button
                    type="button"
                    key={frame.frame_index}
                    title={tooltip}
                    onClick={() => setPreviewFrame(frame)}
                    className="w-36 shrink-0 overflow-hidden rounded-md border text-left transition-colors outline-none hover:border-ring focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <img
                      src={detectionFrameUrl(
                        baseUrl,
                        recording.id,
                        frame.thumbnail,
                      )}
                      alt={`Detection at ${frame.timestamp_sec}s`}
                      className="aspect-video w-full object-cover"
                      // The strip scrolls horizontally, so most of these
                      // are off screen on open.
                      loading="lazy"
                      decoding="async"
                    />
                    <div className="flex items-center justify-between px-2 py-1 text-xs">
                      <span className="text-muted-foreground tabular-nums">
                        {frame.timestamp_sec}s
                      </span>
                      <span className="flex gap-1">
                        {classes.has("person") && (
                          <SubjectBadge subject="human" iconOnly />
                        )}
                        {classes.has("cat") && (
                          <SubjectBadge subject="cat" iconOnly />
                        )}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}
        {/* Nested dialog: Radix stacks it above the recording, and Escape
            closes the preview first, then the recording. */}
        <Dialog
          open={previewFrame !== null}
          onOpenChange={(open) => !open && setPreviewFrame(null)}
        >
          <DialogContent
            showCloseButton={false}
            aria-describedby={undefined}
            className="max-w-[95vw] bg-transparent p-0 ring-0 sm:max-w-[95vw]"
          >
            <DialogTitle className="sr-only">
              Detection frame preview
            </DialogTitle>
            {previewFrame && (
              <img
                src={detectionFrameUrl(
                  baseUrl,
                  recording.id,
                  previewFrame.thumbnail,
                )}
                alt={`Detection at ${previewFrame.timestamp_sec}s`}
                className="max-h-[90vh] w-full rounded-md object-contain"
              />
            )}
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

export default ClipPlaybackModal;
