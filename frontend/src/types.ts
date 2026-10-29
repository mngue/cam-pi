export interface Camera {
  id: string;
  name: string;
  url: string;
}

export interface HealthError {
  timestamp: string;
  level: string;
  logger?: string;
  message: string;
}

export interface HealthStatus {
  cpu_percent: number | null;
  cpu_count: number | null;
  cpu_physical_count: number | null;
  cpu_freq_mhz: number | null;
  cpu_model: string | null;
  pi_model: string | null;
  memory_percent: number | null;
  memory_total_gb: number | null;
  process_memory_mb: number | null;
  cpu_temp_c: number | null;
  disk_free_gb: number | null;
  disk_total_gb: number | null;
  backend_uptime_seconds: number;
  audio_available: boolean;
  last_recording_time: string | null;
  recent_errors: HealthError[];
}

export interface ResourceMetricSummary {
  avg: number | null;
  max: number | null;
}

export interface ResourceDiskSummary {
  latest: number | null;
  min: number | null;
}

export interface ResourceWindowSummary {
  label: string;
  seconds: number;
  sample_count: number;
  first_timestamp: string;
  last_timestamp: string;
  mode_counts: Record<string, number>;
  viewer_count: ResourceMetricSummary;
  cpu_percent: ResourceMetricSummary;
  load_1m: ResourceMetricSummary;
  memory_percent: ResourceMetricSummary;
  process_memory_mb: ResourceMetricSummary;
  cpu_temp_c: ResourceMetricSummary;
  disk_free_gb: ResourceDiskSummary;
}

export interface ResourceSummary {
  generated_at: string;
  sample_count: number;
  windows: ResourceWindowSummary[];
  assistant_digest: string;
}

export interface DailyResourceReport {
  date: string;
  sample_count: number;
  expected_samples: number;
  coverage_percent: number;
  first_timestamp?: string | null;
  last_timestamp?: string | null;
  mode_counts: Record<string, number>;
  viewer_count: ResourceMetricSummary;
  cpu_percent: ResourceMetricSummary;
  load_1m: ResourceMetricSummary;
  memory_percent: ResourceMetricSummary;
  process_memory_mb: ResourceMetricSummary;
  cpu_temp_c: ResourceMetricSummary;
  disk_free_gb: {
    start: number | null;
    end: number | null;
    min: number | null;
    delta: number | null;
  };
  warnings: string[];
  ntfy_digest: string;
  assistant_digest: string;
}

export interface Status {
  mode: string;
  viewer_count: number;
  recording_count: number;
  // "archive" when the base URL is jupiter serving from its archive rather
  // than a camera node. Absent on a Pi.
  role?: "camera" | "archive";
  health?: HealthStatus;
  // null while the model is loading or when it could not be loaded
  inference_backend?: "edgetpu" | "cpu" | "disabled" | null;
}

export interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
  has_thumbnail: boolean;
  camera_id?: string;
  camera_name?: string;
  has_human: boolean;
  has_cat: boolean;
  analyzed: boolean;
  // Saved recordings are never deleted, by hand or by disk/retention cleanup
  saved: boolean;
}

export interface DetectionBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface DetectionItem {
  class: string;
  confidence: number;
  box: DetectionBox;
}

export interface DetectionFrame {
  frame_index: number;
  timestamp_sec: number;
  thumbnail: string;
  detections: DetectionItem[];
}

export interface DetectionResult {
  has_human: boolean;
  has_cat: boolean;
  analyzed_at: string;
  frames: DetectionFrame[];
}

export interface RecordingsResponse {
  recordings: Recording[];
  has_more: boolean;
  // Keyset cursor for the next page. Only the archive sends it; a Pi pages
  // by the last row's timestamp.
  next_cursor?: string | null;
}

/** Rectangle in normalized 0-1 frame coordinates. */
export interface MotionZone {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface BackendSettings {
  motion_detection_enabled: boolean;
  motion_threshold: number;
  motion_min_area: number;
  motion_ignore_zones: MotionZone[];
  detection_confidence: number;
  inference_enabled: boolean;
  recording_duration: number;
  pre_record_seconds: number;
  retention_days: number;
  notifications_enabled: boolean;
  ntfy_topic: string;
  notification_cooldown: number;
  daily_resource_report_enabled: boolean;
  daily_resource_report_time: string;
  exposure_value: number;
}
