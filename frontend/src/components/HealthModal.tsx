import { useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { getDailyResourceReport, getResourceSummary } from "../api/cameraApi";
import { queryKeys } from "../api/queryKeys";
import { useStatus } from "../hooks/useStatus";
import { useSettings } from "../hooks/useSettings";
import { useModalDialog } from "../hooks/useModalDialog";
import type { HealthError, ResourceWindowSummary, Status } from "../types";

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
    <div className="health-stat-card">
      <span>{label}</span>
      <strong>{value}</strong>
      {detail && <small>{detail}</small>}
    </div>
  );
}

function HealthDetail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function ErrorItem({ error }: { error: HealthError }) {
  return (
    <li className="health-error">
      <div>
        <strong>{error.level || "Unknown"}</strong>
        <span>{formatTimestamp(error.timestamp)}</span>
      </div>
      <p>{error.message || "Unavailable"}</p>
    </li>
  );
}

function ResourceBaseline({ window }: { window: ResourceWindowSummary | undefined }) {
  if (!window) {
    return (
      <div className="health-empty">
        No resource samples have been collected yet
      </div>
    );
  }

  return (
    <div className="health-detail-grid">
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
      <HealthDetail label="Modes" value={formatModeCounts(window.mode_counts)} />
    </div>
  );
}

function HealthModal({ baseUrl, onClose }: Props) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalDialog(true, dialogRef, onClose);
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
  const resourceWindow = resourceSummary?.windows[resourceSummary.windows.length - 1];
  const dailyReport = dailyReportQuery.data;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        ref={dialogRef}
        className="modal health-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="health-modal-title"
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <div className="modal-title-group">
            <h3 id="health-modal-title">Camera Health</h3>
            <span>Updated {formatUpdatedAt(statusQuery.dataUpdatedAt)}</span>
          </div>
          <button
            data-autofocus
            onClick={onClose}
            aria-label="Close camera health"
          >
            &#x2715;
          </button>
        </div>
        <div className="health-body">
          {statusQuery.isError ? (
            <div className="health-empty health-error-state">
              Failed to load camera health
            </div>
          ) : (
            <>
              <div className="health-stat-grid">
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

              <div className="health-sections">
                <section className="health-section">
                  <div className="health-section-header">
                    <h4>Camera</h4>
                    <span className="health-mode">
                      {status?.mode ?? "Unknown"}
                    </span>
                  </div>
                  <div className="health-detail-grid">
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
                  </div>
                </section>

                <section className="health-section">
                  <div className="health-section-header">
                    <h4>Storage Policy</h4>
                  </div>
                  <div className="health-detail-grid">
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
                  </div>
                  <p className="health-policy-note">
                    Recordings older than the retention window are removed.
                    If free space falls below 1 GB, Cat Cam deletes the oldest
                    recordings first until enough space is available.
                  </p>
                </section>

                <section className="health-section">
                  <div className="health-section-header">
                    <h4>Recent Errors</h4>
                  </div>
                  {recentErrors.length > 0 ? (
                    <ul className="health-error-list">
                      {recentErrors.map((error, index) => (
                        <ErrorItem
                          key={`${error.timestamp}-${error.level}-${index}`}
                          error={error}
                        />
                      ))}
                    </ul>
                  ) : (
                    <div className="health-empty">
                      No recent warnings or errors
                    </div>
                  )}
                </section>

                <section className="health-section health-section-wide">
                  <div className="health-section-header">
                    <h4>Resource Baseline</h4>
                    <span>
                      {resourceSummary?.sample_count == null
                        ? "No samples"
                        : `${resourceSummary.sample_count} samples`}
                    </span>
                  </div>
                  {resourceSummaryQuery.isError ? (
                    <div className="health-empty health-error-state">
                      Failed to load resource baseline
                    </div>
                  ) : (
                    <>
                      <ResourceBaseline window={resourceWindow} />
                      {resourceSummary?.assistant_digest && (
                        <pre className="resource-digest">
                          {resourceSummary.assistant_digest}
                        </pre>
                      )}
                    </>
                  )}
                </section>

                <section className="health-section health-section-wide">
                  <div className="health-section-header">
                    <h4>Daily Report</h4>
                    <span>
                      {dailyReport
                        ? `${dailyReport.sample_count}/${dailyReport.expected_samples} samples`
                        : "No report"}
                    </span>
                  </div>
                  {dailyReportQuery.isError ? (
                    <div className="health-empty health-error-state">
                      Failed to load daily report
                    </div>
                  ) : dailyReport ? (
                    <pre className="resource-digest">
                      {dailyReport.assistant_digest}
                    </pre>
                  ) : (
                    <div className="health-empty">
                      No daily report samples have been collected yet
                    </div>
                  )}
                </section>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default HealthModal;
