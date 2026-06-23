from enum import Enum


class CameraState(Enum):
    STREAMING = "streaming"
    MONITORING = "monitoring"
    RECORDING = "recording"
