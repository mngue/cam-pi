import { useRef, useState, type PointerEvent } from "react";
import { X } from "lucide-react";
import { snapshotUrl } from "../api/mediaUrls";
import type { MotionZone } from "../types";
import { Button } from "@/components/ui/button";

interface Props {
  baseUrl: string;
  zones: MotionZone[];
  onChange: (zones: MotionZone[]) => void;
}

// Matches MAX_IGNORE_ZONES in backend/catcam/config/settings.py.
const MAX_ZONES = 20;
// Drags smaller than this (as a fraction of the frame) are treated as clicks.
const MIN_ZONE_SIZE = 0.02;

const clamp = (value: number) => Math.min(1, Math.max(0, value));
const round = (value: number) => Math.round(value * 1000) / 1000;

function toZone(
  a: { x: number; y: number },
  b: { x: number; y: number },
): MotionZone {
  const x = round(Math.min(a.x, b.x));
  const y = round(Math.min(a.y, b.y));
  return {
    x,
    y,
    w: Math.min(round(Math.abs(a.x - b.x)), 1 - x),
    h: Math.min(round(Math.abs(a.y - b.y)), 1 - y),
  };
}

const zoneStyle = (zone: MotionZone) => ({
  left: `${zone.x * 100}%`,
  top: `${zone.y * 100}%`,
  width: `${zone.w * 100}%`,
  height: `${zone.h * 100}%`,
});

/** Draw rectangles on a snapshot; motion inside them never triggers a recording. */
function MotionZonesEditor({ baseUrl, zones, onChange }: Props) {
  const overlayRef = useRef<HTMLDivElement>(null);
  const [start, setStart] = useState<{ x: number; y: number } | null>(null);
  const [current, setCurrent] = useState<{ x: number; y: number } | null>(null);
  // One snapshot per editor mount; the busting key keeps the browser from
  // reusing a stale frame from an earlier open.
  const [snapshotKey] = useState(() => Date.now());
  const [snapshotFailed, setSnapshotFailed] = useState(false);
  // Size the box to the frame so zones are drawn on an unstretched image;
  // 16:9 is only the placeholder until the snapshot loads.
  const [aspectRatio, setAspectRatio] = useState(16 / 9);
  const full = zones.length >= MAX_ZONES;

  const point = (event: PointerEvent) => {
    const rect = overlayRef.current!.getBoundingClientRect();
    return {
      x: clamp((event.clientX - rect.left) / rect.width),
      y: clamp((event.clientY - rect.top) / rect.height),
    };
  };

  const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (full || event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const p = point(event);
    setStart(p);
    setCurrent(p);
  };

  const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (start) setCurrent(point(event));
  };

  const handlePointerUp = (event: PointerEvent<HTMLDivElement>) => {
    if (!start) return;
    const zone = toZone(start, point(event));
    setStart(null);
    setCurrent(null);
    if (zone.w >= MIN_ZONE_SIZE && zone.h >= MIN_ZONE_SIZE) {
      onChange([...zones, zone]);
    }
  };

  const cancelDraw = () => {
    setStart(null);
    setCurrent(null);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-sm">
        <span>Ignore zones</span>
        <Button
          variant="ghost"
          size="sm"
          disabled={zones.length === 0}
          onClick={() => onChange([])}
        >
          Clear
        </Button>
      </div>
      <div
        className="relative overflow-hidden rounded-md border bg-muted"
        style={{ aspectRatio }}
      >
        {snapshotFailed ? (
          <p className="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-muted-foreground">
            Snapshot unavailable
          </p>
        ) : (
          <img
            src={`${snapshotUrl(baseUrl)}?t=${snapshotKey}`}
            alt="Camera snapshot"
            className="absolute inset-0 size-full object-fill select-none"
            draggable={false}
            onLoad={(event) => {
              const { naturalWidth, naturalHeight } = event.currentTarget;
              if (naturalWidth && naturalHeight) {
                setAspectRatio(naturalWidth / naturalHeight);
              }
            }}
            onError={() => setSnapshotFailed(true)}
          />
        )}
        <div
          ref={overlayRef}
          className={`absolute inset-0 touch-none ${full ? "cursor-not-allowed" : "cursor-crosshair"}`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={cancelDraw}
        >
          {zones.map((zone, index) => (
            <div
              key={`${zone.x}-${zone.y}-${zone.w}-${zone.h}-${index}`}
              className="absolute border border-destructive bg-destructive/30"
              style={zoneStyle(zone)}
            >
              <button
                type="button"
                aria-label={`Remove zone ${index + 1}`}
                className="absolute top-0.5 right-0.5 rounded-sm bg-background/80 p-0.5 text-foreground hover:bg-background"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => onChange(zones.filter((_, i) => i !== index))}
              >
                <X className="size-3" />
              </button>
            </div>
          ))}
          {start && current && (
            <div
              className="pointer-events-none absolute border border-dashed border-destructive bg-destructive/20"
              style={zoneStyle(toZone(start, current))}
            />
          )}
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        {full
          ? `Limit of ${MAX_ZONES} zones reached.`
          : "Drag on the image to mark areas where motion is ignored, such as a swaying tree or a busy street."}
      </p>
    </div>
  );
}

export default MotionZonesEditor;
