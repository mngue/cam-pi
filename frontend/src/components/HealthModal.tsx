import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { getDailyResourceReport, getResourceSummary } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import { useStatus } from "../hooks/useStatus";
import { useSettings } from "../hooks/useSettings";
import type { HealthError, ResourceWindowSummary, Status } from "../types";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { formatDateTime } from "@/lib/format";

interface Props {
  baseUrl: string;
  onClose: () => void;
}

function formatPercent(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)}%`;
}

function formatGb(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)} GB`;
}

function formatMb(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(1)} MB`;
}

function formatMhz(value: number | null | undefined): string {
  return value == null ? "Unknown" : `${value.toFixed(0)} MHz`;
}

function formatCpuCores(
  logical: number | null | undefined,
  physical: number | null | undefined,
): string {
  if (logical == null) return "Unknown cores";
  if (physical == null || physical === logical) return `${logical} cores`;
  return `${logical} logical / ${physical} physical`;
}

function formatTemp(value: number | null | undefined): string {
  return value == null ? "Unavailable" : `${value.toFixed(1)} C`;
}

function formatUptime(seconds: number | undefined): string {
  if (seconds == null) return "Unknown";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function formatTimestamp(value: string | number | null | undefined): string {
  if (value == null || value === "") return "Unknown";
  if (typeof value === "string") return formatDateTime(value);
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

function formatUpdatedAt(value: number): string {
  if (!value) return "Unknown";
  return new Date(value).toLocaleString();
}

function formatBool(value: boolean | null | undefined): string {
  if (value == null) return "Unknown";
  return value ? "Available" : "Unavailable";
}

function formatModeCounts(value: Record<string, number> | undefined): string {
  if (!value) return "Unknown";
  const entries = Object.entries(value);
  if (entries.length === 0) return "Unknown";
  return entries.map(([mode, count]) => `${mode} ${count}`).join(", ");
}

function StatCard({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string;
}) {
  return (
    <Card size="sm" className="gap-1">
      <CardContent className="gap-1">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className="text-xl font-semibold tabular-nums">{value}</p>
        {detail && <p className="text-xs text-muted-foreground">{detail}</p>}
      </CardContent>
    </Card>
  );
}

function HealthDetail({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium break-words">{value}</dd>
    </div>
  );
}

function DetailGrid({ children }: { children: ReactNode }) {
  return <dl className="grid grid-cols-2 gap-x-4 gap-y-3">{children}</dl>;
}

function Empty({ children, error }: { children: ReactNode; error?: boolean }) {
  return (
    <p
      className={
        error ? "text-sm text-destructive" : "text-sm text-muted-foreground"
      }
    >
      {children}
    </p>
  );
}

function Digest({ children }: { children: ReactNode }) {
  return (
    <pre className="mt-3 max-h-60 overflow-auto rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
      {children}
    </pre>
  );
}

function Section({
  title,
  aside,
  wide,
  children,
}: {
  title: string;
  aside?: ReactNode;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <Card size="sm" className={wide ? "md:col-span-2" : undefined}>
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle className="text-sm">{title}</CardTitle>
        {aside && (
          <span className="text-xs text-muted-foreground">{aside}</span>
        )}
      </CardHeader>
      <CardContent className="block">{children}</CardContent>
    </Card>
  );
}

function ErrorItem({ error }: { error: HealthError }) {
  return (
    <li className="space-y-1 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2 text-xs">
        <Badge
          variant={
            error.level?.toUpperCase() === "ERROR" ? "destructive" : "secondary"
          }
        >
          {error.level || "Unknown"}
        </Badge>
        <span className="text-muted-foreground">
          {formatTimestamp(error.timestamp)}
        </span>
      </div>
      <p className="text-sm break-words">{error.message || "Unavailable"}</p>
    </li>
  );
}

function ResourceBaseline({
  window,
}: {
  window: ResourceWindowSummary | undefined;
}) {
  if (!window) {
    return <Empty>No resource samples have been collected yet</Empty>;
  }

  return (
    <DetailGrid>
      <HealthDetail
        label="Samples"
        value={`${window.sample_count} over ${window.label}`}
      />
      <HealthDetail
        label="CPU Avg / Peak"
        value={`${formatPercent(window.cpu_percent.avg)} / ${formatPercent(window.cpu_percent.max)}`}
      />
      <HealthDetail
        label="Memory Avg / Peak"
        value={`${formatPercent(window.memory_percent.avg)} / ${formatPercent(window.memory_percent.max)}`}
      />
      <HealthDetail
        label="Temp Avg / Peak"
        value={`${formatTemp(window.cpu_temp_c.avg)} / ${formatTemp(window.cpu_temp_c.max)}`}
      />
      <HealthDetail
        label="Process Avg / Peak"
        value={`${formatMb(window.process_memory_mb.avg)} / ${formatMb(window.process_memory_mb.max)}`}
      />
      <HealthDetail
        label="Disk Latest / Min"
        value={`${formatGb(window.disk_free_gb.latest)} / ${formatGb(window.disk_free_gb.min)}`}
      />
      <HealthDetail
        label="Load Avg / Peak"
        value={`${window.load_1m.avg?.toFixed(2) ?? "Unknown"} / ${window.load_1m.max?.toFixed(2) ?? "Unknown"}`}
      />
      <HealthDetail
        label="Modes"
        value={formatModeCounts(window.mode_counts)}
      />
    </DetailGrid>
  );
}

function HealthModal({ baseUrl, onClose }: Props) {
  const statusQuery = useStatus(baseUrl, 5000, true);
  const settingsQuery = useSettings(baseUrl);
  const resourceSummaryQuery = useQuery({
    queryKey: queryKeys.resourceSummary(baseUrl, 24),
    queryFn: () => getResourceSummary(baseUrl, 24),
    refetchInterval: 60000,
  });
  const dailyReportQuery = useQuery({
    queryKey: queryKeys.dailyResourceReport(baseUrl),
    queryFn: () => getDailyResourceReport(baseUrl),
    refetchInterval: 60000,
  });
  const status = statusQuery.data as Status | undefined;
  const health = status?.health;
  const recentErrors = health?.recent_errors ?? [];
  const resourceSummary = resourceSummaryQuery.data;
  const resourceWindow =
    resourceSummary?.windows[resourceSummary.windows.length - 1];
  const dailyReport = dailyReportQuery.data;

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[85vh] flex-col gap-0 p-0 sm:max-w-3xl">
        <DialogHeader className="border-b px-6 py-4">
          <DialogTitle>Camera Health</DialogTitle>
          <DialogDescription>
            Updated {formatUpdatedAt(statusQuery.dataUpdatedAt)}
          </DialogDescription>
        </DialogHeader>
        <div className="flex-1 space-y-4 overflow-y-auto p-4 sm:p-6">
          {statusQuery.isError ? (
            <Empty error>Failed to load camera health</Empty>
          ) : (
            <>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <StatCard
                  label="Memory"
                  value={formatPercent(health?.memory_percent)}
                  detail={`${formatGb(health?.memory_total_gb)} total`}
                />
                <StatCard
                  label="CPU"
                  value={formatPercent(health?.cpu_percent)}
                  detail={formatCpuCores(
                    health?.cpu_count,
                    health?.cpu_physical_count,
                  )}
                />
                <StatCard label="Temp" value={formatTemp(health?.cpu_temp_c)} />
                <StatCard
                  label="Disk Avail"
                  value={formatGb(health?.disk_free_gb)}
                  detail={`${formatGb(health?.disk_total_gb)} total`}
                />
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                <Section
                  title="Camera"
                  aside={
                    <Badge variant="outline">{status?.mode ?? "Unknown"}</Badge>
                  }
                >
                  <DetailGrid>
                    <HealthDetail
                      label="Mode"
                      value={status?.mode ?? "Unknown"}
                    />
                    <HealthDetail
                      label="Viewers"
                      value={
                        status?.viewer_count == null
                          ? "Unknown"
                          : String(status.viewer_count)
                      }
                    />
                    <HealthDetail
                      label="Audio"
                      value={formatBool(health?.audio_available)}
                    />
                    <HealthDetail
                      label="Pi Model"
                      value={health?.pi_model ?? "Unknown"}
                    />
                    <HealthDetail
                      label="CPU Model"
                      value={health?.cpu_model ?? "Unknown"}
                    />
                    <HealthDetail
                      label="CPU Frequency"
                      value={formatMhz(health?.cpu_freq_mhz)}
                    />
                    <HealthDetail
                      label="Process Memory"
                      value={formatMb(health?.process_memory_mb)}
                    />
                    <HealthDetail
                      label="Uptime"
                      value={formatUptime(health?.backend_uptime_seconds)}
                    />
                    <HealthDetail
                      label="Last Recording"
                      value={formatTimestamp(health?.last_recording_time)}
                    />
                  </DetailGrid>
                </Section>

                <Section title="Storage Policy">
                  <DetailGrid>
                    <HealthDetail
                      label="Free Space"
                      value={formatGb(health?.disk_free_gb)}
                    />
                    <HealthDetail
                      label="Retention"
                      value={
                        settingsQuery.data?.retention_days == null
                          ? "Unknown"
                          : `${settingsQuery.data.retention_days} days`
                      }
                    />
                  </DetailGrid>
                  <p className="mt-3 text-xs text-muted-foreground">
                    Recordings older than the retention window are removed. If
                    free space falls below 1 GB, Cat Cam deletes the oldest
                    recordings first until enough space is available.
                  </p>
                </Section>

                <Section title="Recent Errors" wide>
                  {recentErrors.length > 0 ? (
                    <ul className="space-y-2">
                      {recentErrors.map((error, index) => (
                        <ErrorItem
                          key={`${error.timestamp}-${error.level}-${index}`}
                          error={error}
                        />
                      ))}
                    </ul>
                  ) : (
                    <Empty>No recent warnings or errors</Empty>
                  )}
                </Section>

                <Section
                  title="Resource Baseline"
                  wide
                  aside={
                    resourceSummary?.sample_count == null
                      ? "No samples"
                      : `${resourceSummary.sample_count} samples`
                  }
                >
                  {resourceSummaryQuery.isError ? (
                    <Empty error>Failed to load resource baseline</Empty>
                  ) : (
                    <>
                      <ResourceBaseline window={resourceWindow} />
                      {resourceSummary?.assistant_digest && (
                        <Digest>{resourceSummary.assistant_digest}</Digest>
                      )}
                    </>
                  )}
                </Section>

                <Section
                  title="Daily Report"
                  wide
                  aside={
                    dailyReport
                      ? `${dailyReport.sample_count}/${dailyReport.expected_samples} samples`
                      : "No report"
                  }
                >
                  {dailyReportQuery.isError ? (
                    <Empty error>Failed to load daily report</Empty>
                  ) : dailyReport ? (
                    <Digest>{dailyReport.assistant_digest}</Digest>
                  ) : (
                    <Empty>
                      No daily report samples have been collected yet
                    </Empty>
                  )}
                </Section>
              </div>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

export default HealthModal;
