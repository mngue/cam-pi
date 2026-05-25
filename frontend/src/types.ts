export interface Camera {
  id: string;
  name: string;
  url: string;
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
