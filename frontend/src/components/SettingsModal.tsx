import { useEffect, useState } from "react";

interface Props {
  baseUrl?: string;
  onClose: () => void;
  streamTimeout: number;
  onStreamTimeoutChange: (val: number) => void;
}

interface BackendSettings {
  motion_detection_enabled: boolean;
  motion_threshold: number;
  motion_min_area: number;
  recording_duration: number;
  pre_record_seconds: number;
  retention_days: number;
  notifications_enabled: boolean;
  ntfy_topic: string;
  notification_cooldown: number;
  exposure_value: number;
}

function SettingsModal({ baseUrl = "", onClose, streamTimeout, onStreamTimeoutChange }: Props) {
  const [settings, setSettings] = useState<BackendSettings | null>(null);
  const [localStreamTimeout, setLocalStreamTimeout] = useState(streamTimeout);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    fetch(`${baseUrl}/settings`)
      .then((res) => res.json())
      .then((data: BackendSettings) => setSettings(data))
      .catch(() => setError("Failed to load settings"));
  }, [baseUrl]);

  const handleSave = async () => {
    if (!settings) return;
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(settings),
      });
      if (res.status === 422) {
        const data = await res.json();
        const messages = data.detail?.map((d: { msg: string }) => d.msg).join(", ") ?? "Validation error";
        setError(messages);
        setSaving(false);
        return;
      }
      if (!res.ok) {
        setError("Failed to save settings");
        setSaving(false);
        return;
      }
      onStreamTimeoutChange(localStreamTimeout);
      onClose();
    } catch {
      setError("Failed to save settings");
    }
    setSaving(false);
  };

  const update = <K extends keyof BackendSettings>(key: K, value: BackendSettings[K]) => {
    setSettings((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal settings-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Settings</h3>
          <button onClick={onClose}>&#x2715;</button>
        </div>
        <div className="settings-body">
          {!settings ? (
            <p style={{ color: "#888", padding: "1rem" }}>{error ?? "Loading..."}</p>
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
                    onChange={(e) => update("motion_detection_enabled", e.target.checked)}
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
                    onChange={(e) => update("motion_threshold", parseFloat(e.target.value))}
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
                    onChange={(e) => update("motion_min_area", parseFloat(e.target.value))}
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
                    onChange={(e) => update("exposure_value", parseFloat(e.target.value))}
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
                    onChange={(e) => update("recording_duration", parseInt(e.target.value))}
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
                    onChange={(e) => update("pre_record_seconds", parseInt(e.target.value))}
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
                    onChange={(e) => update("retention_days", parseInt(e.target.value))}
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
                    onChange={(e) => update("notifications_enabled", e.target.checked)}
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
                    onChange={(e) => update("notification_cooldown", parseInt(e.target.value))}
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
                    onChange={(e) => setLocalStreamTimeout(parseInt(e.target.value))}
                  />
                </div>
              </div>

              {error && <div className="settings-error">{error}</div>}

              <div className="settings-actions">
                <button className="settings-cancel" onClick={onClose}>
                  Cancel
                </button>
                <button className="settings-save" onClick={handleSave} disabled={saving}>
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
