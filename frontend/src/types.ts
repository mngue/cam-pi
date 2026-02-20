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
}
