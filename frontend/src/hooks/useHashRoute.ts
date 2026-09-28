import { useEffect, useState } from "react";

// `#/` is the dashboard, `#/camera/<id>` a camera. Kept in the hash so the
// browser Back button returns to the dashboard and a camera can be
// bookmarked, without a router dependency or server-side fallback routes.
function cameraIdFromHash(): string | null {
  const match = window.location.hash.match(/^#\/camera\/(.+)$/);
  return match ? decodeURIComponent(match[1]) : null;
}

export function cameraHref(id: string): string {
  return `#/camera/${encodeURIComponent(id)}`;
}

export const DASHBOARD_HREF = "#/";

export function useHashCameraId(): string | null {
  const [cameraId, setCameraId] = useState(cameraIdFromHash);
  useEffect(() => {
    const onChange = () => setCameraId(cameraIdFromHash());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return cameraId;
}
