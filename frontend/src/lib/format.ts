// Backends send ISO 8601 timestamps with the Pi's UTC offset, so Date places
// them on the right instant and toLocale* renders them in the browser's zone.
// Nodes that predate that send naive "YYYY-MM-DD HH:MM:SS"; swapping the space
// for "T" makes those parse (as browser-local) in Safari too.
export function parseTimestamp(timestamp: string): Date {
  return new Date(timestamp.replace(" ", "T"));
}

export function formatDateTime(timestamp: string): string {
  const date = parseTimestamp(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString();
}

export function formatTimeAgo(timestamp: string): string {
  const date = parseTimestamp(timestamp);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${Math.floor(diffHours / 24)}d ago`;
}
