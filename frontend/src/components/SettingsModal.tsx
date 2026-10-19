import { useState, type ComponentProps, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { useSettings, useUpdateSettings } from "../hooks/useSettings";
import { useStatus } from "../hooks/useStatus";
import MotionZonesEditor from "./MotionZonesEditor";
import type { BackendSettings, Status } from "../types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";

interface Props {
  baseUrl?: string;
  onClose: () => void;
  streamTimeout: number;
  onStreamTimeoutChange: (val: number) => void;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4">
      <h4 className="text-xs font-medium tracking-wider text-muted-foreground uppercase">
        {title}
      </h4>
      {children}
    </section>
  );
}

function SliderRow({
  label,
  display,
  value,
  min,
  max,
  step,
  onChange,
}: {
  label: string;
  display: string | number;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (value: number) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-sm">
        <span>{label}</span>
        <span className="text-muted-foreground tabular-nums">{display}</span>
      </div>
      <Slider
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={[value]}
        onValueChange={([next]) => onChange(next)}
      />
    </div>
  );
}

function SwitchRow({
  id,
  label,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between">
      <Label htmlFor={id}>{label}</Label>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

function InputRow({
  id,
  label,
  ...props
}: { id: string; label: string } & ComponentProps<typeof Input>) {
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} {...props} />
    </div>
  );
}

const INFERENCE_BACKEND_LABELS: Record<
  NonNullable<Status["inference_backend"]>,
  string
> = {
  edgetpu: "Running on Coral Edge TPU",
  cpu: "Running on CPU",
  disabled: "Off",
};

function SettingsModal({
  baseUrl = "",
  onClose,
  streamTimeout,
  onStreamTimeoutChange,
}: Props) {
  // Unedited settings come straight from the query, so a background refetch
  // shows up until the user starts editing. Edits live in a draft tagged
  // with the node they belong to, so switching nodes drops them.
  const [draft, setDraft] = useState<{
    baseUrl: string;
    settings: BackendSettings;
  } | null>(null);
  const [localStreamTimeout, setLocalStreamTimeout] = useState(streamTimeout);
  const [saveError, setSaveError] = useState<string | null>(null);
  const settingsQuery = useSettings(baseUrl);
  const inferenceBackend = useStatus(baseUrl, 5000).data?.inference_backend;
  const updateSettingsMutation = useUpdateSettings(baseUrl);
  const saving = updateSettingsMutation.isPending;
  const settings =
    draft?.baseUrl === baseUrl ? draft.settings : (settingsQuery.data ?? null);
  const error =
    saveError ??
    (!settings && settingsQuery.isError ? "Failed to load settings" : null);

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
    setSaveError(null);
    try {
      await updateSettingsMutation.mutateAsync(settings);
      setDraft(null);
      onStreamTimeoutChange(localStreamTimeout);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setSaveError(validationMessage(err.payload));
        return;
      }
      setSaveError("Failed to save settings");
    }
  };

  const update = <K extends keyof BackendSettings>(
    key: K,
    value: BackendSettings[K],
  ) => {
    if (!settings) return;
    setDraft({ baseUrl, settings: { ...settings, [key]: value } });
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="flex max-h-[85vh] flex-col gap-0 p-0 sm:max-w-md"
        aria-describedby={undefined}
      >
        <DialogHeader className="border-b px-6 py-4">
          <DialogTitle>Settings</DialogTitle>
        </DialogHeader>
        {!settings ? (
          <p className="px-6 py-8 text-sm text-muted-foreground">
            {error ?? "Loading..."}
          </p>
        ) : (
          <>
            <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
              <Section title="Motion Detection">
                <SwitchRow
                  id="motion-enabled"
                  label="Enabled"
                  checked={settings.motion_detection_enabled}
                  onChange={(v) => update("motion_detection_enabled", v)}
                />
                <SliderRow
                  label="Sensitivity threshold"
                  display={settings.motion_threshold.toFixed(1)}
                  value={settings.motion_threshold}
                  min={1}
                  max={100}
                  step={0.5}
                  onChange={(v) => update("motion_threshold", v)}
                />
                <SliderRow
                  label="Min area %"
                  display={settings.motion_min_area.toFixed(1)}
                  value={settings.motion_min_area}
                  min={0.1}
                  max={10}
                  step={0.1}
                  onChange={(v) => update("motion_min_area", v)}
                />
                <MotionZonesEditor
                  baseUrl={baseUrl}
                  zones={settings.motion_ignore_zones ?? []}
                  onChange={(zones) => update("motion_ignore_zones", zones)}
                />
              </Section>
              <Separator />
              <Section title="Detection">
                <SwitchRow
                  id="inference-enabled"
                  label="Detect cats & people after recording"
                  checked={settings.inference_enabled}
                  onChange={(v) => update("inference_enabled", v)}
                />
                {inferenceBackend !== undefined && (
                  <p className="text-sm text-muted-foreground">
                    {inferenceBackend
                      ? INFERENCE_BACKEND_LABELS[inferenceBackend]
                      : "Model not loaded"}
                  </p>
                )}
              </Section>
              <Separator />
              <Section title="Camera">
                <SliderRow
                  label="Exposure (EV)"
                  display={settings.exposure_value.toFixed(1)}
                  value={settings.exposure_value}
                  min={-8}
                  max={8}
                  step={0.5}
                  onChange={(v) => update("exposure_value", v)}
                />
              </Section>
              <Separator />
              <Section title="Recording">
                <SliderRow
                  label="Duration (seconds)"
                  display={settings.recording_duration}
                  value={settings.recording_duration}
                  min={5}
                  max={120}
                  step={5}
                  onChange={(v) => update("recording_duration", v)}
                />
                <SliderRow
                  label="Pre-record (seconds)"
                  display={settings.pre_record_seconds}
                  value={settings.pre_record_seconds}
                  min={0}
                  max={15}
                  step={1}
                  onChange={(v) => update("pre_record_seconds", v)}
                />
                <SliderRow
                  label="Retention (days)"
                  display={settings.retention_days}
                  value={settings.retention_days}
                  min={1}
                  max={365}
                  step={1}
                  onChange={(v) => update("retention_days", v)}
                />
              </Section>
              <Separator />
              <Section title="Notifications">
                <SwitchRow
                  id="notifications-enabled"
                  label="Enabled"
                  checked={settings.notifications_enabled}
                  onChange={(v) => update("notifications_enabled", v)}
                />
                <InputRow
                  id="ntfy-topic"
                  label="ntfy topic"
                  type="text"
                  value={settings.ntfy_topic}
                  onChange={(e) => update("ntfy_topic", e.target.value)}
                />
                <SliderRow
                  label="Cooldown (seconds)"
                  display={settings.notification_cooldown}
                  value={settings.notification_cooldown}
                  min={30}
                  max={3600}
                  step={30}
                  onChange={(v) => update("notification_cooldown", v)}
                />
                <SwitchRow
                  id="daily-report-enabled"
                  label="Daily resource report"
                  checked={settings.daily_resource_report_enabled}
                  onChange={(v) => update("daily_resource_report_enabled", v)}
                />
                <InputRow
                  id="daily-report-time"
                  label="Daily report time"
                  type="time"
                  value={settings.daily_resource_report_time}
                  onChange={(e) =>
                    update("daily_resource_report_time", e.target.value)
                  }
                />
              </Section>
              <Separator />
              <Section title="Streaming">
                <SliderRow
                  label="Auto-pause timeout (seconds)"
                  display={localStreamTimeout}
                  value={localStreamTimeout}
                  min={30}
                  max={300}
                  step={10}
                  onChange={setLocalStreamTimeout}
                />
              </Section>
            </div>
            <DialogFooter className="border-t px-6 py-4">
              {error && (
                <p className="mr-auto self-center text-sm text-destructive">
                  {error}
                </p>
              )}
              <Button variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button onClick={handleSave} disabled={saving}>
                {saving ? "Saving..." : "Save"}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

export default SettingsModal;
