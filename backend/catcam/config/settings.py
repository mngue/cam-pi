import logging
import os
import re
from dataclasses import asdict, dataclass, field, fields

from catcam.config import store

logger = logging.getLogger(__name__)

VALIDATION_RANGES = {
    "motion_threshold": (1.0, 100.0),
    "motion_min_area": (0.1, 10.0),
    "recording_duration": (5, 120),
    "pre_record_seconds": (0, 15),
    "retention_days": (1, 365),
    "notification_cooldown": (30, 3600),
    "detection_confidence": (0.1, 1.0),
    "exposure_value": (-8.0, 8.0),
}

#: Cap on ignore zones; each is a cheap rectangle fill, this only bounds junk input.
MAX_IGNORE_ZONES = 20


def _validate_ignore_zones(value) -> str | None:
    """Return an error message, or None if ``value`` is a valid zone list."""
    if not isinstance(value, list):
        return "Must be a list of zones"
    if len(value) > MAX_IGNORE_ZONES:
        return f"At most {MAX_IGNORE_ZONES} zones"
    for zone in value:
        if not isinstance(zone, dict) or set(zone) != {"x", "y", "w", "h"}:
            return "Each zone needs exactly x, y, w and h"
        coords = zone.values()
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in coords):
            return "Zone coordinates must be numbers"
        if not all(0.0 <= v <= 1.0 for v in coords):
            return "Zone coordinates must be between 0 and 1"
        if zone["w"] <= 0 or zone["h"] <= 0:
            return "Zones must have a positive width and height"
        if zone["x"] + zone["w"] > 1.0 + 1e-9 or zone["y"] + zone["h"] > 1.0 + 1e-9:
            return "Zones must fit inside the frame"
    return None


@dataclass
class Settings:
    motion_detection_enabled: bool = True
    motion_threshold: float = 25.0
    motion_min_area: float = 0.5
    # Normalized {x, y, w, h} rectangles excluded from motion detection.
    motion_ignore_zones: list[dict] = field(default_factory=list)
    recording_duration: int = 30
    pre_record_seconds: int = 5
    retention_days: int = 30
    notifications_enabled: bool = True
    ntfy_topic: str = ""
    notification_cooldown: int = 300
    daily_resource_report_enabled: bool = False
    daily_resource_report_time: str = "23:55"
    detection_confidence: float = 0.5
    inference_enabled: bool = True
    exposure_value: float = -1.5

    def __post_init__(self):
        if not self.ntfy_topic:
            self.ntfy_topic = os.environ.get("NTFY_TOPIC", "")

    def save(self):
        document = store.load()
        document["settings"] = self.to_dict()
        store.save(document)
        logger.info("Settings saved to %s", store.CONFIG_FILE)

    def update(self, data: dict) -> dict[str, str]:
        errors: dict[str, str] = {}
        known_fields = {f.name for f in fields(self)}

        for key, value in data.items():
            if key not in known_fields:
                errors[key] = f"Unknown setting: {key}"
                continue

            if key in VALIDATION_RANGES:
                min_val, max_val = VALIDATION_RANGES[key]
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    errors[key] = f"Must be a number between {min_val} and {max_val}"
                    continue
                if not (min_val <= numeric <= max_val):
                    errors[key] = f"Must be between {min_val} and {max_val}"
                    continue
            if key == "motion_ignore_zones":
                zone_error = _validate_ignore_zones(value)
                if zone_error:
                    errors[key] = zone_error
                    continue
            if key == "daily_resource_report_time":
                if not isinstance(value, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", value):
                    errors[key] = "Must use HH:MM 24-hour time"
                    continue

        if not errors:
            for key, value in data.items():
                if key in known_fields:
                    # Cast to the field's type
                    field_type = next(f.type for f in fields(self) if f.name == key)
                    if field_type is bool:
                        setattr(self, key, bool(value))
                    elif field_type is int:
                        setattr(self, key, int(value))
                    elif field_type is float:
                        setattr(self, key, float(value))
                    elif key == "motion_ignore_zones":
                        setattr(
                            self,
                            key,
                            [{k: float(zone[k]) for k in ("x", "y", "w", "h")} for zone in value],
                        )
                    else:
                        setattr(self, key, value)
            self.save()

        return errors

    def to_dict(self) -> dict:
        return asdict(self)


def _load_settings() -> Settings:
    data = store.load()["settings"]
    known_fields = {f.name for f in fields(Settings)}
    filtered = {k: v for k, v in data.items() if k in known_fields}
    zones = filtered.get("motion_ignore_zones")
    if zones is not None and (zone_error := _validate_ignore_zones(zones)):
        # A bad hand edit must not take motion detection down with it.
        logger.warning("Ignoring invalid motion_ignore_zones in %s: %s", store.CONFIG_FILE, zone_error)
        del filtered["motion_ignore_zones"]
    try:
        return Settings(**filtered)
    except Exception:
        logger.exception("Invalid settings in %s, using defaults", store.CONFIG_FILE)
        return Settings()


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = _load_settings()
    return _settings
