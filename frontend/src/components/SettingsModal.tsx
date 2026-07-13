import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { useSettings, useUpdateSettings } from "../hooks/useSettings";
import { useModalDialog } from "../hooks/useModalDialog";
import type { BackendSettings } from "../types";

interface Props {
  baseUrl?: string;
  onClose: () => void;
  streamTimeout: number;
  onStreamTimeoutChange: (val: number) => void;
}

function SettingsModal({
  baseUrl = "",
  onClose,
  streamTimeout,
  onStreamTimeoutChange,
}: Props) {
  const [settings, setSettings] = useState<BackendSettings | null>(null);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [localStreamTimeout, setLocalStreamTimeout] = useState(streamTimeout);
  const [error, setError] = useState<string | null>(null);
  const loadedSettingsRef = useRef<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const settingsQuery = useSettings(baseUrl);
  const updateSettingsMutation = useUpdateSettings(baseUrl);
  const saving = updateSettingsMutation.isPending;
  useModalDialog(true, dialogRef, onClose);

  useEffect(() => {
    if (
      settingsQuery.data &&
      (loadedSettingsRef.current !== baseUrl || !settingsDirty)
    ) {
      loadedSettingsRef.current = baseUrl;
      setSettings(settingsQuery.data);
      setSettingsDirty(false);
      setError(null);
    } else if (settingsQuery.isError) {
      setError("Failed to load settings");
    }
  }, [baseUrl, settingsDirty, settingsQuery.data, settingsQuery.isError]);

  const validationMessage = (payload: unknown) => {
    if (!payload || typeof payload !== "object") return "Validation error";
    const data = payload as {
      errors?: Record<string, string>;
      detail?: { msg?: string }[];
    };
    if (data.errors) {
      return Object.values(data.errors).join(", ") || "Validation error";
    }
    if (Array.isArray(data.detail)) {
      return (
        data.detail
          .map((detail) => detail.msg)
          .filter(Boolean)
          .join(", ") || "Validation error"
      );
    }
    return "Validation error";
  };

  const handleSave = async () => {
    if (!settings) return;
    setError(null);
    try {
      await updateSettingsMutation.mutateAsync(settings);
      setSettingsDirty(false);
      onStreamTimeoutChange(localStreamTimeout);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setError(validationMessage(err.payload));
        return;
      }
      setError("Failed to save settings");
    }
  };

  const update = <K extends keyof BackendSettings>(
    key: K,
    value: BackendSettings[K],
  ) => {
    setSettingsDirty(true);
    setSettings((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        ref={dialogRef}
        className="modal settings-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-modal-title"
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <h3 id="settings-modal-title">Settings</h3>
          <button
            data-autofocus
            onClick={onClose}
            aria-label="Close settings"
          >&#x2715;</button>
        </div>
        <div className="settings-body">
          {!settings ? (
            <p style={{ color: "#888", padding: "1rem" }}>
              {error ?? "Loading..."}
            </p>
          ) : (
            <>
              {/* Motion Detection */}
              <div className="settings-section">
                <h4>Motion Detection</h4>
                <label className="settings-toggle">
                  <span>Enabled</span>
                  <input
                    type="checkbox"
                    checked={settings.motion_detection_enabled}
                    onChange={(e) =>
                      update("motion_detection_enabled", e.target.checked)
                    }
                  />
                </label>
                <div className="settings-range">
                  <span>
                    <span>Sensitivity threshold</span>
                    <span>{settings.motion_threshold.toFixed(1)}</span>
                  </span>
                  <input
                    type="range"
                    min={1}
                    max={100}
                    step={0.5}
                    value={settings.motion_threshold}
                    onChange={(e) =>
                      update("motion_threshold", parseFloat(e.target.value))
                    }
                  />
                </div>
                <div className="settings-range">
                  <span>
                    <span>Min area %</span>
                    <span>{settings.motion_min_area.toFixed(1)}</span>
                  </span>
                  <input
                    type="range"
                    min={0.1}
                    max={10}
                    step={0.1}
                    value={settings.motion_min_area}
                    onChange={(e) =>
                      update("motion_min_area", parseFloat(e.target.value))
                    }
                  />
                </div>
              </div>

              {/* Camera */}
              <div className="settings-section">
                <h4>Camera</h4>
                <div className="settings-range">
                  <span>
                    <span>Exposure (EV)</span>
                    <span>{settings.exposure_value.toFixed(1)}</span>
                  </span>
                  <input
                    type="range"
                    min={-8}
                    max={8}
                    step={0.5}
                    value={settings.exposure_value}
                    onChange={(e) =>
                      update("exposure_value", parseFloat(e.target.value))
                    }
                  />
                </div>
              </div>

              {/* Recording */}
              <div className="settings-section">
                <h4>Recording</h4>
                <div className="settings-range">
                  <span>
                    <span>Duration (seconds)</span>
                    <span>{settings.recording_duration}</span>
                  </span>
                  <input
                    type="range"
                    min={5}
                    max={120}
                    step={5}
                    value={settings.recording_duration}
                    onChange={(e) =>
                      update("recording_duration", parseInt(e.target.value))
                    }
                  />
                </div>
                <div className="settings-range">
                  <span>
                    <span>Pre-record (seconds)</span>
                    <span>{settings.pre_record_seconds}</span>
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={15}
                    step={1}
                    value={settings.pre_record_seconds}
                    onChange={(e) =>
                      update("pre_record_seconds", parseInt(e.target.value))
                    }
                  />
                </div>
                <div className="settings-range">
                  <span>
                    <span>Retention (days)</span>
                    <span>{settings.retention_days}</span>
                  </span>
                  <input
                    type="range"
                    min={1}
                    max={365}
                    step={1}
                    value={settings.retention_days}
                    onChange={(e) =>
                      update("retention_days", parseInt(e.target.value))
                    }
                  />
                </div>
              </div>

              {/* Notifications */}
              <div className="settings-section">
                <h4>Notifications</h4>
                <label className="settings-toggle">
                  <span>Enabled</span>
                  <input
                    type="checkbox"
                    checked={settings.notifications_enabled}
                    onChange={(e) =>
                      update("notifications_enabled", e.target.checked)
                    }
                  />
                </label>
                <div className="settings-input">
                  <span>ntfy topic</span>
                  <input
                    type="text"
                    value={settings.ntfy_topic}
                    onChange={(e) => update("ntfy_topic", e.target.value)}
                  />
                </div>
                <div className="settings-range">
                  <span>
                    <span>Cooldown (seconds)</span>
                    <span>{settings.notification_cooldown}</span>
                  </span>
                  <input
                    type="range"
                    min={30}
                    max={3600}
                    step={30}
                    value={settings.notification_cooldown}
                    onChange={(e) =>
                      update("notification_cooldown", parseInt(e.target.value))
                    }
                  />
                </div>
                <label className="settings-toggle">
                  <span>Daily resource report</span>
                  <input
                    type="checkbox"
                    checked={settings.daily_resource_report_enabled}
                    onChange={(e) =>
                      update("daily_resource_report_enabled", e.target.checked)
                    }
                  />
                </label>
                <div className="settings-input">
                  <span>Daily report time</span>
                  <input
                    type="time"
                    value={settings.daily_resource_report_time}
                    onChange={(e) =>
                      update("daily_resource_report_time", e.target.value)
                    }
                  />
                </div>
              </div>

              {/* Streaming */}
              <div className="settings-section">
                <h4>Streaming</h4>
                <div className="settings-range">
                  <span>
                    <span>Auto-pause timeout (seconds)</span>
                    <span>{localStreamTimeout}</span>
                  </span>
                  <input
                    type="range"
                    min={30}
                    max={300}
                    step={10}
                    value={localStreamTimeout}
                    onChange={(e) =>
                      setLocalStreamTimeout(parseInt(e.target.value))
                    }
                  />
                </div>
              </div>

              {error && <div className="settings-error">{error}</div>}

              <div className="settings-actions">
                <button className="settings-cancel" onClick={onClose}>
                  Cancel
                </button>
                <button
                  className="settings-save"
                  onClick={handleSave}
                  disabled={saving}
                >
                  {saving ? "Saving..." : "Save"}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default SettingsModal;
