# shadcn/ui Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the frontend's hand-written CSS and custom widgets with Tailwind v4 + shadcn/ui (stock neutral dark), with no change to data flow.

**Architecture:** Tailwind v4 via `@tailwindcss/vite`, shadcn components generated into `frontend/src/components/ui/`. Each feature component is ported in its own commit, which also deletes the CSS file it made obsolete. Hooks, `api/`, and `types.ts` are untouched apart from deleting `useTheme` and `useModalDialog`.

**Tech Stack:** React 19, Vite 5, TypeScript 7, Tailwind CSS v4, shadcn/ui (Radix), react-day-picker v9, lucide-react, pnpm.

**Spec:** `docs/superpowers/specs/2026-09-25-shadcn-migration-design.md`

## Global Constraints

- All commands run from `frontend/` unless stated otherwise. Package manager is pnpm; never npm or yarn.
- Every commit must pass `pnpm run build` (runs `tsc` then `vite build`). There is no frontend test suite, and adding one is out of scope. The build is the gate.
- Dark only: `<html class="dark">`. No light theme, no toggle.
- Stock shadcn neutral tokens. The only custom tokens are `--status-live`, `--status-monitoring`, `--status-recording`.
- Do not change anything in `src/api/`, `src/types.ts`, or `src/hooks/` except deleting `useTheme.ts` (Task 1) and `useModalDialog.ts` (Task 4).
- Preserve exactly:
  - the MJPEG `<img>` lifecycle in LiveFeed (the `imgRef.current.src = ""` in `stopStream`);
  - `loading="lazy"` and `decoding="async"` on list thumbnails and detection frames;
  - list thumbnails' `width={80} height={60}`;
  - the `recordingThumbnailUrl(..., rec.analyzed)` `?v=` key;
  - detections fetched only after `<video>` `canplay`/`onError`.
- `LiveFeed` must unmount when the Recordings view is active. Never use `TabsContent` for the panel views.
- Icons come from `lucide-react`. No emoji or glyph icons remain, except the `/human.jpeg` and `/cat.jpeg` images.
- Commit messages end with: `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`
- Work on branch `feat/shadcn-migration` (already created).

## File Structure

| File | Status | Responsibility |
| --- | --- | --- |
| `frontend/vite.config.ts` | modify | add Tailwind plugin and `@` alias |
| `frontend/tsconfig.json` | modify | `@/*` path |
| `frontend/index.html` | modify | static `class="dark"`, drop the theme script |
| `frontend/components.json` | create (CLI) | shadcn config |
| `frontend/src/lib/utils.ts` | create (CLI) | `cn()` |
| `frontend/src/components/ui/*.tsx` | create (CLI) | shadcn primitives |
| `frontend/src/index.css` | modify | Tailwind, shadcn tokens, status tokens; old `@import`s removed as tasks port |
| `frontend/src/components/SubjectBadge.tsx` | create | Human/Cat badge shared by the list and the recording modal |
| `frontend/src/components/RecordingModal.tsx` | create | recording dialog and nested frame-preview dialog, extracted from App |
| `frontend/src/components/SettingsModal.tsx` | rewrite view | |
| `frontend/src/components/HealthModal.tsx` | rewrite view | |
| `frontend/src/components/RecordingList.tsx` | rewrite view | |
| `frontend/src/components/DateRangePicker.tsx` | rewrite | Calendar adapter |
| `frontend/src/components/LiveFeed.tsx` | rewrite view | |
| `frontend/src/App.tsx` | rewrite view | shell, header, tabs |
| `frontend/src/hooks/useTheme.ts` | delete (Task 1) | |
| `frontend/src/hooks/useModalDialog.ts` | delete (Task 4) | |
| `frontend/src/styles/*.css` | delete progressively | |
| `CLAUDE.md` | modify (Task 8) | frontend notes |

---

### Task 1: Foundation: React 19, Tailwind v4, shadcn

**Files:**
- Modify: `frontend/package.json`, `frontend/pnpm-lock.yaml` (via pnpm)
- Modify: `frontend/vite.config.ts`, `frontend/tsconfig.json`, `frontend/index.html`, `frontend/src/index.css`, `frontend/src/App.tsx` (two lines)
- Create (CLI): `frontend/components.json`, `frontend/src/lib/utils.ts`, `frontend/src/components/ui/{button,dialog,tabs,switch,checkbox,slider,input,label,toggle-group,toggle,collapsible,calendar,badge,card,separator,skeleton}.tsx`
- Delete: `frontend/src/hooks/useTheme.ts`

**Interfaces:**
- Produces:
  - the `@/` import alias to `src/`;
  - `cn()` from `@/lib/utils`;
  - every `@/components/ui/*` module listed above;
  - Tailwind colors `bg-status-live`, `bg-status-monitoring`, `bg-status-recording` (plus `text-*`/`border-*` variants).

- [ ] **Step 1: Record the baseline bundle size**

```bash
pnpm install && pnpm run build
gzip -c dist/assets/*.js | wc -c   # JS bytes gzipped
gzip -c dist/assets/*.css | wc -c  # CSS bytes gzipped
```
Write both numbers down; Task 8 compares against them.

- [ ] **Step 2: Upgrade React and add Tailwind**

```bash
pnpm add react@^19 react-dom@^19
pnpm add -D @types/react@^19 @types/react-dom@^19 tailwindcss @tailwindcss/vite @types/node
```

- [ ] **Step 3: Configure Vite**

Replace `frontend/vite.config.ts` with:

```ts
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 3000,
    host: "0.0.0.0",
    allowedHosts: ["pi4cam"],
  },
});
```

- [ ] **Step 4: Add the path alias to tsconfig**

In `frontend/tsconfig.json` `compilerOptions`, add the lines below. Do not add `baseUrl`: TypeScript 7 removed it, and `paths` resolve relative to the tsconfig.

```json
    "paths": {
      "@/*": ["./src/*"]
    },
```

- [ ] **Step 5: Put Tailwind first in index.css**

The old stylesheets stay imported until their components are ported. Replace `frontend/src/index.css` with:

```css
@import "tailwindcss";
@import "./styles/theme.css";
@import "./styles/base.css";
@import "./styles/header.css";
@import "./styles/live-feed.css";
@import "./styles/recordings.css";
@import "./styles/modal.css";
@import "./styles/filters.css";
@import "./styles/settings.css";
@import "./styles/health.css";
@import "./styles/controls.css";
```

- [ ] **Step 6: Run shadcn init**

```bash
pnpm dlx shadcn@latest init
```
Answers: component library/primitive **Radix** (if asked); style **new-york** (or the default if only one is offered); base color **Neutral**; CSS variables **yes**. If the CLI asks to overwrite `src/index.css`, answer **no to replacing the file**; it should *append* its `@theme inline`, `:root`, `.dark` and `@layer base` blocks. Afterwards confirm that:
- `components.json` exists with `"aliases": { "components": "@/components", "utils": "@/lib/utils", ... }` and `"iconLibrary": "lucide"`;
- `src/lib/utils.ts` exports `cn`;
- `lucide-react`, `clsx`, `tailwind-merge`, `class-variance-authority` and `tw-animate-css` are in `package.json`;
- `src/index.css` still begins with the `@import` lines from Step 5, now followed by the shadcn blocks. If the CLI dropped the `./styles/*.css` imports, re-add them directly after `@import "tailwindcss";` (every `@import` must precede other rules).

- [ ] **Step 7: Add the components**

```bash
pnpm dlx shadcn@latest add button dialog tabs switch checkbox slider input label toggle-group collapsible calendar badge card separator skeleton
```
Expected: files appear in `src/components/ui/` (`toggle.tsx` comes along with toggle-group), and `react-day-picker` plus the `@radix-ui/*` (or `radix-ui`) packages are added to `package.json`.

- [ ] **Step 8: Add the status tokens**

Append to the end of `frontend/src/index.css`:

```css
/* State signals: the only colors outside shadcn's neutral palette. */
:root {
  --status-live: oklch(0.72 0.17 150);
  --status-monitoring: oklch(0.8 0.14 85);
  --status-recording: oklch(0.64 0.21 25);
}

@theme inline {
  --color-status-live: var(--status-live);
  --color-status-monitoring: var(--status-monitoring);
  --color-status-recording: var(--status-recording);
}
```

- [ ] **Step 9: Make it permanently dark and delete useTheme**

In `frontend/index.html`, replace the `<html lang="en">` tag and remove the inline `<script>` that sets `data-theme`. The `data-theme` attribute stays for now because `styles/theme.css` selects on it; Task 7 removes it.

```html
<html lang="en" class="dark" data-theme="dark">
```

In `frontend/src/App.tsx` delete `import { useTheme } from "./hooks/useTheme";` and the `useTheme();` line. Then:

```bash
git rm src/hooks/useTheme.ts
```

- [ ] **Step 10: Build**

Run: `pnpm run build`
Expected: succeeds. If `tsc` reports errors inside `src/components/ui/*`, they come from TypeScript 7 strictness on generated code. Fix them minimally in the generated file and note the change in the commit message.

- [ ] **Step 11: Smoke-check the dev server**

Run `pnpm run dev` and open `http://localhost:3000`. The page renders. Styling may be off because the preflight reset now applies, and that is expected. There are no console errors about React versions.

- [ ] **Step 12: Commit**

```bash
git add -A frontend
git commit -m "build(frontend): add Tailwind v4 + shadcn/ui, upgrade to React 19

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: SettingsModal

**Files:**
- Modify: `frontend/src/components/SettingsModal.tsx` (the imports, the `useModalDialog`/`dialogRef` lines, and the whole `return (...)`)
- Modify: `frontend/src/index.css` (remove `@import "./styles/settings.css";`)
- Delete: `frontend/src/styles/settings.css`

**Interfaces:**
- Consumes: `@/components/ui/{dialog,button,slider,switch,input,label,separator}`.
- Produces: the same default export and `Props` as today (`baseUrl?`, `onClose`, `streamTimeout`, `onStreamTimeoutChange`). `App.tsx` is unchanged.

- [ ] **Step 1: Replace imports and remove the modal hook**

Top of file:

```tsx
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { useSettings, useUpdateSettings } from "../hooks/useSettings";
import type { BackendSettings } from "../types";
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
```

Delete `const dialogRef = useRef<HTMLDivElement>(null);` and `useModalDialog(true, dialogRef, onClose);`. Keep `loadedSettingsRef`, which still uses `useRef`.

- [ ] **Step 2: Add row helpers above `function SettingsModal`**

```tsx
function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4">
      <h4 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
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
        <span className="tabular-nums text-muted-foreground">{display}</span>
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
}: { id: string; label: string } & React.ComponentProps<typeof Input>) {
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} {...props} />
    </div>
  );
}
```

`React.ComponentProps` needs the `React` namespace. Add `import type * as React from "react";` if `tsc` complains, or import `ComponentProps` from `"react"` and use it directly.

- [ ] **Step 3: Replace the `return (...)` of `SettingsModal`**

The slider ranges and steps are copied from the current file. Change none of them.

```tsx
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
```

The old integer sliders called `parseInt`. Radix `Slider` returns numbers that are already multiples of an integer `step`, so no conversion is needed.

- [ ] **Step 4: Remove the old stylesheet**

```bash
sed -i '' '/styles\/settings.css/d' src/index.css
git rm src/styles/settings.css
```

- [ ] **Step 5: Build**

Run: `pnpm run build`. Expected: succeeds.

- [ ] **Step 6: Manual check**

With `pnpm run dev` and the backend reachable (see CLAUDE.md "Dev server"), open Settings and check that:
- every slider moves and updates its number;
- the Switches toggle;
- Escape and clicking the backdrop close the dialog;
- Save closes it and persists the value (reopen to confirm);
- if you set `ntfy_topic` to something the backend rejects, the red error appears in the footer.

- [ ] **Step 7: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): port SettingsModal to shadcn Dialog

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: HealthModal

**Files:**
- Modify: `frontend/src/components/HealthModal.tsx` (imports; `StatCard`, `HealthDetail`, `ErrorItem`, `ResourceBaseline` markup; the whole `return (...)` of `HealthModal`)
- Modify: `frontend/src/index.css` (remove the `health.css` import)
- Delete: `frontend/src/styles/health.css`

**Interfaces:**
- Consumes: `@/components/ui/{dialog,card,badge}`.
- Produces: the same default export and `Props` (`baseUrl`, `onClose`).

- [ ] **Step 1: Imports**

Replace `import { useRef } from "react";` and the `useModalDialog` import with:

```tsx
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
```

Delete the `dialogRef` and `useModalDialog(...)` lines in `HealthModal`. Keep all `format*` helpers unchanged.

- [ ] **Step 2: Replace the small presentational components**

```tsx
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
    <Card className="gap-1 py-4">
      <CardContent className="space-y-1 px-4">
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
      <dd className="truncate text-sm font-medium" title={value}>
        {value}
      </dd>
    </div>
  );
}

function DetailGrid({ children }: { children: ReactNode }) {
  return <dl className="grid grid-cols-2 gap-x-4 gap-y-3">{children}</dl>;
}

function Empty({ children, error }: { children: ReactNode; error?: boolean }) {
  return (
    <p className={error ? "text-sm text-destructive" : "text-sm text-muted-foreground"}>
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
    <Card className={wide ? "gap-3 py-4 md:col-span-2" : "gap-3 py-4"}>
      <CardHeader className="flex flex-row items-center justify-between px-4">
        <CardTitle className="text-sm">{title}</CardTitle>
        {aside && <span className="text-xs text-muted-foreground">{aside}</span>}
      </CardHeader>
      <CardContent className="px-4">{children}</CardContent>
    </Card>
  );
}

function ErrorItem({ error }: { error: HealthError }) {
  return (
    <li className="space-y-1 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2 text-xs">
        <Badge variant={error.level?.toUpperCase() === "ERROR" ? "destructive" : "secondary"}>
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
```

In `ResourceBaseline`, replace `<div className="health-empty">…</div>` with `<Empty>No resource samples have been collected yet</Empty>`, and replace the outer `<div className="health-detail-grid">…</div>` with `<DetailGrid>…</DetailGrid>`. The `HealthDetail` children stay unchanged.

- [ ] **Step 3: Replace the `return (...)` of `HealthModal`**

```tsx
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
                  detail={formatCpuCores(health?.cpu_count, health?.cpu_physical_count)}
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
                  aside={<Badge variant="outline">{status?.mode ?? "Unknown"}</Badge>}
                >
                  <DetailGrid>
                    <HealthDetail label="Mode" value={status?.mode ?? "Unknown"} />
                    <HealthDetail
                      label="Viewers"
                      value={status?.viewer_count == null ? "Unknown" : String(status.viewer_count)}
                    />
                    <HealthDetail label="Audio" value={formatBool(health?.audio_available)} />
                    <HealthDetail label="Pi Model" value={health?.pi_model ?? "Unknown"} />
                    <HealthDetail label="CPU Model" value={health?.cpu_model ?? "Unknown"} />
                    <HealthDetail label="CPU Frequency" value={formatMhz(health?.cpu_freq_mhz)} />
                    <HealthDetail label="Process Memory" value={formatMb(health?.process_memory_mb)} />
                    <HealthDetail label="Uptime" value={formatUptime(health?.backend_uptime_seconds)} />
                    <HealthDetail
                      label="Last Recording"
                      value={formatTimestamp(health?.last_recording_time)}
                    />
                  </DetailGrid>
                </Section>

                <Section title="Storage Policy">
                  <DetailGrid>
                    <HealthDetail label="Free Space" value={formatGb(health?.disk_free_gb)} />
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
                    Recordings older than the retention window are removed.
                    If free space falls below 1 GB, Cat Cam deletes the oldest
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
                    <Empty>No daily report samples have been collected yet</Empty>
                  )}
                </Section>
              </div>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
```

- [ ] **Step 4: Remove the old stylesheet**

```bash
sed -i '' '/styles\/health.css/d' src/index.css
git rm src/styles/health.css
```

- [ ] **Step 5: Build**

Run: `pnpm run build`. Expected: succeeds.

- [ ] **Step 6: Manual check**

Open Stats and check that:
- there are 4 stat cards on desktop and 2 per row at phone width (use devtools responsive mode at 375px);
- the sections render and the body scrolls;
- Escape closes the dialog.

- [ ] **Step 7: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): port HealthModal to shadcn Dialog and Card

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: SubjectBadge and RecordingModal extraction

**Files:**
- Create: `frontend/src/components/SubjectBadge.tsx`
- Create: `frontend/src/components/RecordingModal.tsx`
- Modify: `frontend/src/App.tsx`: remove the recording and preview modal JSX, `previewFrame`, `videoRef`, `recordingDialogRef`, `previewDialogRef`, `videoReady`, the detections query, both `useModalDialog` calls, the body-lock `useLayoutEffect`, and the now-unused imports
- Modify: `frontend/src/index.css` (remove the `modal.css` import)
- Delete: `frontend/src/styles/modal.css`, `frontend/src/hooks/useModalDialog.ts`

**Interfaces:**
- Consumes: `useRecordingDetections(baseUrl: string, recordingId: string | undefined)` from `src/hooks/useRecordingDetections.ts`; `recordingVideoUrl(baseUrl, id)` and `detectionFrameUrl(baseUrl, recordingId, thumbnail)` from `src/api/mediaUrls.ts`; the `Recording` and `DetectionFrame` types.
- Produces:
  - `export function SubjectBadge({ subject, iconOnly }: { subject: "human" | "cat"; iconOnly?: boolean }): JSX.Element`, which Task 5 also uses;
  - `export default function RecordingModal({ recording, baseUrl, onClose }: { recording: Recording; baseUrl: string; onClose: () => void })`.

- [ ] **Step 1: Confirm modal.css holds nothing that other components use**

```bash
grep -o '^\.[a-z-]*' src/styles/modal.css | sort -u
```
Some of those classes are still used by unported components, most likely `.badge*`, which RecordingList still uses. For each one, run `grep -rn "<class>" src/components src/App.tsx`. Move any still-referenced rule blocks into `src/styles/recordings.css` so they survive until Task 5.

- [ ] **Step 2: Create `SubjectBadge.tsx`**

```tsx
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const SUBJECTS = {
  human: { label: "Human", icon: "/human.jpeg" },
  cat: { label: "Cat", icon: "/cat.jpeg" },
} as const;

export function SubjectBadge({
  subject,
  iconOnly = false,
}: {
  subject: keyof typeof SUBJECTS;
  iconOnly?: boolean;
}) {
  const { label, icon } = SUBJECTS[subject];
  return (
    <Badge
      variant="secondary"
      className={cn("gap-1 pl-0.5", iconOnly && "px-0.5")}
      title={label}
    >
      <img
        src={icon}
        alt={iconOnly ? label : ""}
        className="size-4 rounded-full object-cover"
      />
      {!iconOnly && label}
    </Badge>
  );
}
```

- [ ] **Step 3: Create `RecordingModal.tsx`**

`videoReady` resets because App keys this component on `recording.id`, so opening a different recording remounts it. That replaces the old `useEffect` reset.

```tsx
import { useState } from "react";
import { Download } from "lucide-react";
import { detectionFrameUrl, recordingVideoUrl } from "../api/mediaUrls";
import { useRecordingDetections } from "../hooks/useRecordingDetections";
import type { DetectionFrame, Recording } from "../types";
import { SubjectBadge } from "./SubjectBadge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface Props {
  recording: Recording;
  baseUrl: string;
  onClose: () => void;
}

function RecordingModal({ recording, baseUrl, onClose }: Props) {
  const [previewFrame, setPreviewFrame] = useState<DetectionFrame | null>(null);
  // The detection strip is a few MB of annotated frames. Fetching it the moment
  // the modal opens puts it in a race with the video's first bytes over the
  // Pi's uplink, which is exactly the wrong trade: the strip is below the fold
  // and the video is what the user clicked. Wait until the video can play.
  // onError counts as ready too, so a clip that will not decode still shows
  // whatever the analyzer found in it.
  const [videoReady, setVideoReady] = useState(false);
  const detectionsQuery = useRecordingDetections(
    baseUrl,
    videoReady ? recording.id : undefined,
  );
  const frames = detectionsQuery.data?.frames ?? [];
  const videoUrl = recordingVideoUrl(baseUrl, recording.id);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="gap-3 p-4 sm:max-w-4xl"
        aria-describedby={undefined}
      >
        <DialogHeader className="flex-row items-center gap-2 pr-8">
          <DialogTitle className="truncate">{recording.timestamp}</DialogTitle>
          <Button variant="ghost" size="icon" className="size-8" asChild>
            <a href={videoUrl} download title="Download" aria-label="Download recording">
              <Download />
            </a>
          </Button>
        </DialogHeader>
        <video
          key={recording.id}
          src={videoUrl}
          controls
          autoPlay
          className="max-h-[40vh] w-full rounded-md bg-black sm:max-h-[70vh]"
          onCanPlay={() => setVideoReady(true)}
          onError={() => setVideoReady(true)}
        />
        {frames.length > 0 && (
          <section className="space-y-2">
            <h4 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Detections
            </h4>
            <div className="flex gap-2 overflow-x-auto pb-2">
              {frames.map((frame) => {
                const classes = new Set(frame.detections.map((d) => d.class));
                const tooltip = frame.detections
                  .map((d) => `${d.class === "person" ? "Human" : "Cat"} ${Math.round(d.confidence * 100)}%`)
                  .join("  ");
                return (
                  <button
                    type="button"
                    key={frame.frame_index}
                    title={tooltip}
                    onClick={() => setPreviewFrame(frame)}
                    className="w-36 shrink-0 overflow-hidden rounded-md border text-left transition-colors hover:border-ring focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                  >
                    <img
                      src={detectionFrameUrl(baseUrl, recording.id, frame.thumbnail)}
                      alt={`Detection at ${frame.timestamp_sec}s`}
                      className="aspect-video w-full object-cover"
                      // The strip scrolls horizontally, so most of these
                      // are off screen on open.
                      loading="lazy"
                      decoding="async"
                    />
                    <div className="flex items-center justify-between px-2 py-1 text-xs">
                      <span className="tabular-nums text-muted-foreground">
                        {frame.timestamp_sec}s
                      </span>
                      <span className="flex gap-1">
                        {classes.has("person") && <SubjectBadge subject="human" iconOnly />}
                        {classes.has("cat") && <SubjectBadge subject="cat" iconOnly />}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}
        {/* Nested dialog: Radix stacks it above the recording, and Escape
            closes the preview first, then the recording. */}
        <Dialog
          open={previewFrame !== null}
          onOpenChange={(open) => !open && setPreviewFrame(null)}
        >
          <DialogContent
            showCloseButton={false}
            aria-describedby={undefined}
            className="max-w-[95vw] border-0 bg-transparent p-0 shadow-none sm:max-w-[95vw]"
          >
            <DialogTitle className="sr-only">Detection frame preview</DialogTitle>
            {previewFrame && (
              <img
                src={detectionFrameUrl(baseUrl, recording.id, previewFrame.thumbnail)}
                alt={`Detection at ${previewFrame.timestamp_sec}s`}
                className="max-h-[90vh] w-full rounded-md object-contain"
              />
            )}
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

export default RecordingModal;
```

If the generated `dialog.tsx` has no `showCloseButton` prop (older CLI output), remove that prop. Instead, hide the X with `className="... [&>button:last-child]:hidden"`.

- [ ] **Step 4: Wire it into App.tsx**

In `App.tsx`:
- Imports: remove `useLayoutEffect`, `useRef`, `detectionFrameUrl`, `recordingVideoUrl`, `useRecordingDetections` and `useModalDialog`, and `DetectionFrame` from the types import. Add `import RecordingModal from "./components/RecordingModal";`.
- Delete the state and refs `previewFrame`, `videoRef`, `recordingDialogRef` and `previewDialogRef`.
- Delete the body-lock `useLayoutEffect`, since Radix locks scrolling itself.
- Delete the comment block and code from `// The detection strip is a few MB…` through `const detectionResult = …` and the two `useModalDialog(...)` calls.
- Replace the whole `{selectedRecording && ( <div className="modal-overlay" …> … )}` block and the whole `{previewFrame && (…)}` block with:

```tsx
        {selectedRecording && (
          <RecordingModal
            key={selectedRecording.id}
            recording={selectedRecording}
            baseUrl={baseUrl}
            onClose={() => setSelectedRecording(null)}
          />
        )}
```

- [ ] **Step 5: Delete the hook and stylesheet**

```bash
grep -rn useModalDialog src   # expect no output
git rm src/hooks/useModalDialog.ts src/styles/modal.css
sed -i '' '/styles\/modal.css/d' src/index.css
```

- [ ] **Step 6: Build**

Run: `pnpm run build`. Expected: succeeds. If you get `noUnusedLocals` errors, remove the leftover imports and variables they name.

- [ ] **Step 7: Manual check**

Open a recording that has detections and check that:
1. the video autoplays;
2. the detection strip appears only after the video starts, which you can confirm in the devtools Network tab (the `/detections` request fires after the MP4 request);
3. clicking a frame opens the preview; the first Escape closes the preview only and the second closes the recording;
4. the download button downloads the MP4;
5. after scrolling the recording list down, opening and then closing a recording leaves the list at the same scroll position (repeat in iOS Safari if available);
6. at phone width the video is at most about 40vh tall.

- [ ] **Step 8: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): extract RecordingModal onto shadcn Dialog

Replaces useModalDialog and the manual body scroll lock with Radix
Dialog; the frame preview is a nested dialog so Escape unwinds in order.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 5: RecordingList and DateRangePicker

**Files:**
- Rewrite: `frontend/src/components/DateRangePicker.tsx`
- Modify: `frontend/src/components/RecordingList.tsx`: imports, `filterButton`, `renderHeader`, `filterDrawer`, and all `return (...)` blocks. Keep every hook, handler and formatter unchanged.
- Modify: `frontend/src/index.css` (remove the `recordings.css` and `filters.css` imports)
- Delete: `frontend/src/styles/recordings.css`, `frontend/src/styles/filters.css`

**Interfaces:**
- Consumes: `SubjectBadge` (Task 4); `@/components/ui/{button,calendar,checkbox,collapsible,toggle-group,skeleton}`.
- Produces: `DateRangePicker` keeps `Props { from: string; to: string; onChange: (from: string, to: string) => void }` and its string contract. `from` is `YYYY-MM-DDT00:00` or `""`. `to` is the exclusive bound at 00:00 of the day after the selected end, or `""`.

- [ ] **Step 1: Rewrite `DateRangePicker.tsx`**

Replace the whole file. The date helpers below are unchanged from the old file and define the `from`/`to` contract. `WEEKDAYS`, `MONTHS`, the grid, hover and navigation are deleted.

```tsx
import { useMemo } from "react";
import type { DateRange } from "react-day-picker";
import { Button } from "@/components/ui/button";
import { Calendar } from "@/components/ui/calendar";

interface Props {
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
}

function pad(n: number): string {
  return n.toString().padStart(2, "0");
}

function formatLocalDate(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function startOfDayString(d: Date): string {
  return `${formatLocalDate(d)}T00:00`;
}

function parseDateOnly(value: string): Date | null {
  if (!value) return null;
  const datePart = value.split("T")[0];
  const [y, m, d] = datePart.split("-").map(Number);
  if (!y || !m || !d) return null;
  return new Date(y, m - 1, d);
}

function addDays(d: Date, days: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days);
}

function sameDay(a: Date | null, b: Date | null): boolean {
  if (!a || !b) return false;
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function diffDays(a: Date, b: Date): number {
  const ms = b.getTime() - a.getTime();
  return Math.round(ms / 86400000);
}

function fromExternal(
  from: string,
  to: string,
): { start: Date | null; end: Date | null } {
  const start = parseDateOnly(from);
  const toDate = parseDateOnly(to);
  let end: Date | null = null;
  if (toDate) {
    // Convention: `to` is the exclusive upper bound at 00:00 of the day after the
    // selected end-day. If the time isn't 00:00, fall back to that day directly.
    const timePart = to.split("T")[1] ?? "";
    end =
      timePart === "00:00" || timePart === "" ? addDays(toDate, -1) : toDate;
  }
  return { start, end };
}

function toExternal(
  start: Date | null,
  end: Date | null,
): { from: string; to: string } {
  if (!start && !end) return { from: "", to: "" };
  if (start && !end) return { from: startOfDayString(start), to: "" };
  if (!start && end) return { from: "", to: startOfDayString(addDays(end, 1)) };
  return {
    from: startOfDayString(start!),
    to: startOfDayString(addDays(end!, 1)),
  };
}

function formatRange(start: Date | null, end: Date | null): string {
  if (!start && !end) return "Select a start date";
  const fmt = (d: Date) =>
    d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  if (start && end) {
    if (sameDay(start, end)) return fmt(start);
    const total = diffDays(start, end) + 1;
    return `${fmt(start)} — ${fmt(end)} (${total} day${total === 1 ? "" : "s"})`;
  }
  if (start) return `${fmt(start)} — select end date`;
  return fmt(end!);
}

function DateRangePicker({ from, to, onChange }: Props) {
  const { start, end } = useMemo(() => fromExternal(from, to), [from, to]);
  const selected: DateRange | undefined =
    start || end ? { from: start ?? undefined, to: end ?? undefined } : undefined;

  const handleSelect = (range: DateRange | undefined) => {
    const next = toExternal(range?.from ?? null, range?.to ?? null);
    onChange(next.from, next.to);
  };

  return (
    <div className="space-y-2">
      <div className="flex min-h-8 items-center justify-between gap-2 text-sm">
        <span className="text-muted-foreground">{formatRange(start, end)}</span>
        {(start || end) && (
          <Button variant="ghost" size="sm" onClick={() => onChange("", "")}>
            Clear
          </Button>
        )}
      </div>
      <Calendar
        mode="range"
        selected={selected}
        onSelect={handleSelect}
        defaultMonth={start ?? end ?? undefined}
        className="rounded-md border"
      />
    </div>
  );
}

export default DateRangePicker;
```

Behavior note, as accepted in the spec: react-day-picker v9 may treat the first click as a one-day range (`from === to`). Through `toExternal` that becomes `from = day 00:00`, `to = day+1 00:00`, which filters to that single day. The second click extends it. The old hover preview is gone.

Check the contract by hand after the build. In the drawer, pick Mar 3 to Mar 5, then log or inspect the draft state: it must be `from="…-03-03T00:00"` and `to="…-03-06T00:00"`.

- [ ] **Step 2: Update RecordingList imports**

```tsx
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ListFilter, Play, Video } from "lucide-react";
import { recordingThumbnailUrl } from "../api/mediaUrls";
import {
  flattenRecordings,
  useDeleteRecordings,
  useRecordings,
} from "../hooks/useRecordings";
import { Recording } from "../types";
import DateRangePicker from "./DateRangePicker";
import { SubjectBadge } from "./SubjectBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";
```

- [ ] **Step 3: Replace `filterButton`, `renderHeader`, `filterDrawer`**

```tsx
  const filterButton = (
    <Button
      variant="outline"
      size="icon"
      className="relative"
      onClick={showFilterDrawer ? () => setShowFilterDrawer(false) : openDrawer}
      title="Filter recordings"
      aria-label={showFilterDrawer ? "Close recording filters" : "Filter recordings"}
      aria-expanded={showFilterDrawer}
    >
      <ListFilter />
      {hasActiveFilter && (
        <span className="absolute top-1 right-1 size-2 rounded-full bg-primary" />
      )}
    </Button>
  );

  const renderHeader = (actions?: ReactNode) => (
    <div className="mb-3 flex items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        {filterButton}
        {refreshing && (
          <span className="text-xs text-muted-foreground">updating…</span>
        )}
      </div>
      <div className="flex items-center gap-2">{actions}</div>
    </div>
  );

  const sectionTitle =
    "mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground";

  const filterDrawer = (
    <Collapsible open={showFilterDrawer} onOpenChange={setShowFilterDrawer}>
      <CollapsibleContent>
        <div className="mb-4 space-y-4 rounded-lg border p-4">
          <div>
            <h4 className={sectionTitle}>Subject</h4>
            <ToggleGroup
              type="single"
              variant="outline"
              value={subjectFilter}
              onValueChange={(value) =>
                value && setSubjectFilter(value as "all" | "human" | "cat")
              }
            >
              <ToggleGroupItem value="all">All</ToggleGroupItem>
              <ToggleGroupItem value="human">Humans</ToggleGroupItem>
              <ToggleGroupItem value="cat">Cats</ToggleGroupItem>
            </ToggleGroup>
          </div>
          <div>
            <h4 className={sectionTitle}>Date presets</h4>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={presetToday}>Today</Button>
              <Button variant="outline" size="sm" onClick={presetYesterday}>Yesterday</Button>
              <Button variant="outline" size="sm" onClick={presetLast7Days}>Last 7d</Button>
              <Button variant="outline" size="sm" onClick={presetLast30Days}>Last 30d</Button>
            </div>
          </div>
          <div>
            <h4 className={sectionTitle}>Custom range</h4>
            <DateRangePicker
              from={draftFrom}
              to={draftTo}
              onChange={(f, t) => {
                setDraftFrom(f);
                setDraftTo(t);
              }}
            />
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                size="sm"
                onClick={saveCustomRange}
                disabled={draftFrom === filterFrom && draftTo === filterTo}
              >
                Apply range
              </Button>
              {hasDateFilter && (
                <Button variant="ghost" size="sm" onClick={clearDateFilter}>
                  Clear date filter
                </Button>
              )}
            </div>
          </div>
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
```

`Collapsible` has no trigger, because the filter button keeps its existing `openDrawer` logic, which copies the applied filter into the drafts. `onOpenChange` only matters for keyboard dismissal.

- [ ] **Step 4: Replace the early-return blocks**

```tsx
  const emptyText = "py-10 text-center text-sm text-muted-foreground";

  if (loading) {
    return (
      <div>
        {renderHeader()}
        <RowSkeletons />
      </div>
    );
  }

  if (recordings.length === 0 && !loading) {
    if (hasActiveFilter) {
      return (
        <div>
          {renderHeader()}
          {filterDrawer}
          <p className={emptyText}>No recordings match this filter.</p>
        </div>
      );
    }
    return (
      <div>
        {renderHeader()}
        <p className={emptyText}>
          No recordings yet. Motion-triggered recordings will appear here.
        </p>
      </div>
    );
  }
```

Add this helper at module scope, above `function RecordingList`:

```tsx
function RowSkeletons({ count = 3 }: { count?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-3 p-2">
          <Skeleton className="h-[60px] w-20 rounded-md" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-3 w-24" />
          </div>
        </div>
      ))}
    </div>
  );
}
```

- [ ] **Step 5: Replace the main `return (...)`**

```tsx
  return (
    <div>
      {renderHeader(
        <>
          {editing && selected.size > 0 && (
            <Button
              variant="destructive"
              size="sm"
              onClick={deleteSelected}
              disabled={deleting}
            >
              {deleting ? "Deleting..." : `Delete (${selected.size})`}
            </Button>
          )}
          <Button
            variant={editing ? "secondary" : "outline"}
            size="sm"
            onClick={toggleEditing}
          >
            {editing ? "Done" : "Edit"}
          </Button>
        </>,
      )}
      {filterDrawer}
      {editing && recordings.length > 1 && (
        <Button variant="ghost" size="sm" className="mb-2" onClick={selectAll}>
          {recordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
        </Button>
      )}
      <ul className="space-y-1">
        {recordings.map((rec) => {
          const isSelected = editing && selected.has(rec.id);
          return (
            <li
              key={rec.id}
              className={cn(
                "flex items-center gap-2 rounded-lg border border-transparent",
                isSelected && "border-destructive/60 bg-destructive/10",
              )}
            >
              {editing && (
                <Checkbox
                  className="ml-2"
                  checked={selected.has(rec.id)}
                  onCheckedChange={() => toggleSelect(rec.id)}
                  aria-label={`Select recording ${formatTimestamp(rec.timestamp)}`}
                />
              )}
              <button
                onClick={() => onSelect(rec)}
                className="flex min-w-0 flex-1 items-center gap-3 rounded-lg p-2 text-left transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              >
                {rec.has_thumbnail ? (
                  <img
                    className="h-[60px] w-20 shrink-0 rounded-md border object-cover"
                    src={recordingThumbnailUrl(baseUrl, rec.id, rec.analyzed)}
                    alt=""
                    // The list pages in 20 at a time and grows as you scroll;
                    // without this every thumbnail of every page is fetched the
                    // moment it is added to the DOM, on screen or not. The
                    // intrinsic size matches the h-[60px] w-20 box so lazy rows
                    // still reserve their space and nothing reflows on load.
                    loading="lazy"
                    decoding="async"
                    width={80}
                    height={60}
                  />
                ) : (
                  <span className="flex h-[60px] w-20 shrink-0 items-center justify-center rounded-md border bg-muted">
                    <Video className="size-5 text-muted-foreground" />
                  </span>
                )}
                <span className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="text-sm font-medium">
                    {formatTimestamp(rec.timestamp)}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
                  </span>
                  {(rec.has_human || rec.has_cat) && (
                    <span className="flex gap-1">
                      {rec.has_human && <SubjectBadge subject="human" />}
                      {rec.has_cat && <SubjectBadge subject="cat" />}
                    </span>
                  )}
                </span>
                <Play className="size-4 shrink-0 text-muted-foreground" />
              </button>
            </li>
          );
        })}
      </ul>
      {loadingMore && <RowSkeletons count={2} />}
      <div ref={sentinelRef} style={{ height: 1 }} />
    </div>
  );
```

- [ ] **Step 6: Remove the old stylesheets**

Before deleting, confirm that no remaining component uses their classes:

```bash
for c in $(grep -oh '^\.[a-z][a-z-]*' src/styles/recordings.css src/styles/filters.css | sort -u | tr -d .); do
  grep -rln "\"$c\|$c \|$c\"" src/App.tsx src/components/LiveFeed.tsx && echo "STILL USED: $c"
done
```
Any `STILL USED` class belongs to App or LiveFeed, which are ported in Tasks 6 and 7. Move its rule into `src/styles/base.css` temporarily. Then:

```bash
sed -i '' -e '/styles\/recordings.css/d' -e '/styles\/filters.css/d' src/index.css
git rm src/styles/recordings.css src/styles/filters.css
```

- [ ] **Step 7: Build**

Run: `pnpm run build`. Expected: succeeds.

- [ ] **Step 8: Manual check**

In Recordings, check that:
- the filter button toggles the drawer;
- the subject toggle filters the list;
- each date preset applies and closes the drawer;
- picking a custom range, then Apply range, filters the list, and the summary shows "(N days)";
- Clear date filter works;
- the filter dot appears while a filter is active;
- Edit shows checkboxes, selected rows turn red, Delete (n) deletes, and Select/Deselect all works;
- scrolling to the bottom loads more rows (skeleton rows appear);
- the devtools Network tab shows thumbnails loading lazily.

- [ ] **Step 9: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): port RecordingList and date range to shadcn

DateRangePicker now wraps shadcn Calendar (react-day-picker) behind the
same from/to string contract; the hover range preview is dropped.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 6: LiveFeed

**Files:**
- Modify: `frontend/src/components/LiveFeed.tsx` (imports and the `return (...)` only)
- Modify: `frontend/src/index.css` (remove the `live-feed.css` import)
- Delete: `frontend/src/styles/live-feed.css`

**Interfaces:**
- Consumes: `@/components/ui/{button,badge}`.
- Produces: unchanged `LiveFeedProps`.

- [ ] **Step 1: Imports**

Add:

```tsx
import { Camera, Pause, Play } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
```

- [ ] **Step 2: Replace the `return (...)`**

```tsx
  return (
    <div className="space-y-3">
      <div className="relative overflow-hidden rounded-lg border bg-black">
        {error ? (
          <div className="flex aspect-video items-center justify-center p-8 text-sm text-destructive">
            {error}
          </div>
        ) : isLive ? (
          <div className="relative">
            <img
              ref={imgRef}
              src={streamUrl(baseUrl, streamKey)}
              alt="Live camera feed"
              className="block w-full"
            />
            <div className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between gap-4 bg-gradient-to-b from-black/60 to-transparent p-3 text-xs text-white [text-shadow:0_1px_3px_rgb(0_0_0/0.9)]">
              <div className="flex flex-col gap-0.5">
                <strong className="text-sm font-semibold">{cameraName}</strong>
                <span>{now.toLocaleString()}</span>
              </div>
              {isRecording && (
                <Badge className="animate-pulse bg-status-recording text-white">
                  REC
                </Badge>
              )}
            </div>
          </div>
        ) : (
          <div className="flex aspect-video items-center justify-center">
            <Button onClick={handleResume}>
              <Play />
              Resume Live Feed
            </Button>
          </div>
        )}
      </div>
      {isLive && (
        <div className="flex justify-center gap-2">
          <Button
            variant="outline"
            size="icon"
            onClick={stopStream}
            title="Pause"
            aria-label="Pause live feed"
          >
            <Pause />
          </Button>
          <Button
            variant="outline"
            size="icon"
            onClick={handleSnapshot}
            title="Save snapshot"
            aria-label="Save snapshot"
          >
            <Camera />
          </Button>
          <Button
            variant={isRecording ? "destructive" : "outline"}
            className={cn(!isRecording && "text-status-recording")}
            onClick={handleStartRecording}
            disabled={isRecording || recordingStarting}
            title={isRecording ? "Recording in progress" : "Start recording"}
            aria-label={isRecording ? "Recording in progress" : "Start recording"}
          >
            <span className="size-2 rounded-full bg-current" />
            REC
          </Button>
        </div>
      )}
    </div>
  );
```

- [ ] **Step 3: Remove the stylesheet**

```bash
grep -n "keyframes" src/styles/live-feed.css src/styles/*.css
```
If `@keyframes pulse` lives in `live-feed.css` and a remaining file (App/header) uses it, move it into `base.css`. Tailwind's `animate-pulse` replaces it for REC. Then:

```bash
sed -i '' '/styles\/live-feed.css/d' src/index.css
git rm src/styles/live-feed.css
```

- [ ] **Step 4: Build**

Run: `pnpm run build`. Expected: succeeds.

- [ ] **Step 5: Manual check (on the Pi or over the SSH tunnel)**

Check that:
- the live feed renders with the camera name and a ticking clock over the top gradient;
- Pause stops the stream: in devtools Network the `/stream` request ends, and the backend logs the viewer leaving;
- Resume restarts it;
- Snapshot downloads a JPG;
- REC starts a recording: the button turns red and disabled, and the red pulsing REC badge appears on the feed;
- switching to Recordings ends the `/stream` request.

- [ ] **Step 6: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): port LiveFeed to shadcn Button and Badge

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 7: App shell, header, and removal of the remaining CSS

**Files:**
- Modify: `frontend/src/App.tsx` (the `return (...)` and imports)
- Modify: `frontend/index.html` (drop `data-theme="dark"`)
- Modify: `frontend/src/index.css` (remove all remaining `./styles/*` imports)
- Delete: `frontend/src/styles/` (all remaining files: `theme.css`, `base.css`, `header.css`, `controls.css`, plus anything left over)

**Interfaces:**
- Consumes: `@/components/ui/{button,tabs}`, `RecordingModal` (Task 4).
- Produces: the finished app shell.

- [ ] **Step 1: Imports**

Add:

```tsx
import { Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
```

- [ ] **Step 2: Add the status dot map above `function App`**

```tsx
const STATUS_DOT: Record<string, string> = {
  streaming: "bg-status-live",
  monitoring: "bg-status-monitoring",
  recording: "bg-status-recording animate-pulse",
};
```

- [ ] **Step 3: Replace the `return (...)`**

The `RecordingModal`, `SettingsModal` and `HealthModal` render blocks from Tasks 2–4 stay exactly as they are. Only the wrappers above them change.

```tsx
  return (
    <div className="mx-auto min-h-screen max-w-[1200px] px-3 pb-8 sm:px-5">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b py-3">
        <div className="flex min-w-0 items-baseline gap-2">
          <h1 className="text-lg font-semibold">Cat Cam</h1>
          <span className="truncate text-sm text-muted-foreground">
            {activeCamera?.name ?? "Camera node"}
          </span>
        </div>
        <div className="ml-auto flex items-center gap-2 sm:order-last">
          <Button variant="outline" size="sm" onClick={() => setShowHealth(true)}>
            Stats
          </Button>
          <Button
            variant="outline"
            size="icon"
            onClick={() => setShowSettings(true)}
            aria-label="Open settings"
          >
            <Settings />
          </Button>
        </div>
        {cameras.length > 1 && (
          <Tabs
            className="w-full sm:w-auto"
            value={activeCamera?.id ?? ""}
            onValueChange={(id) => {
              const cam = cameras.find((c) => c.id === id);
              if (!cam) return;
              setActiveCamera(cam);
              setSelectedRecording(null);
            }}
          >
            <TabsList>
              {cameras.map((cam) => (
                <TabsTrigger key={cam.id} value={cam.id}>
                  {cam.name}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        )}
      </header>
      <main className="pt-4">
        {activeCamera && (
          <div>
            <div className="mb-4 flex items-center justify-between gap-3">
              <Tabs
                value={activeView}
                onValueChange={(v) => {
                  setActiveView(v as AppView);
                  setSelectedRecording(null);
                }}
              >
                <TabsList aria-label="Camera views">
                  <TabsTrigger value="live">Live</TabsTrigger>
                  <TabsTrigger value="recordings">Recordings</TabsTrigger>
                </TabsList>
              </Tabs>
              <span className="flex items-center gap-2 text-xs text-muted-foreground capitalize">
                {panelMode && (
                  <span className={cn("size-2 rounded-full", STATUS_DOT[panelMode])} />
                )}
                {panelMode ?? "connecting…"}
              </span>
            </div>
            {/* Rendered conditionally, not via TabsContent: an inactive
                LiveFeed must unmount so its MJPEG connection closes. */}
            {activeView === "live" ? (
              <LiveFeed
                key={activeCamera.id}
                active={!selectedRecording}
                baseUrl={baseUrl}
                cameraName={activeCamera.name}
                streamTimeout={streamTimeout}
              />
            ) : (
              <RecordingList
                key={`rec-${activeCamera.id}`}
                onSelect={handleSelectRecording}
                baseUrl={baseUrl}
              />
            )}
          </div>
        )}
        {/* keep: {selectedRecording && <RecordingModal … />} from Task 4 */}
        {/* keep: {showSettings && <SettingsModal … />} unchanged */}
        {/* keep: {showHealth && <HealthModal … />} unchanged */}
      </main>
    </div>
  );
```

Replace the three `keep` comments with the existing JSX blocks. Do not leave the comments in.

- [ ] **Step 4: Delete all remaining legacy CSS**

```bash
grep -rnE 'className="[^"]*\b(app|panel|panel-tab|panel-body|camera-tab|brand-group|header-actions|stats-button|settings-gear|status-indicator|feed-[a-z-]+|recording-[a-z-]+|filter-[a-z-]+|modal[a-z-]*|health-[a-z-]+|settings-[a-z-]+|badge[a-z-]*|detection-[a-z-]+|preview-[a-z-]+|toolbar-button|resume-button)\b' src --include=*.tsx | grep -v 'components/ui/'
```
Expected: no output, meaning no legacy class names remain. Then:

```bash
git rm -r src/styles
sed -i '' '/\.\/styles\//d' src/index.css
sed -i '' 's/ data-theme="dark"//' index.html
grep -rn "data-theme\|styles/" src index.html   # expect no output
```

- [ ] **Step 5: Build**

Run: `pnpm run build`. Expected: succeeds.

- [ ] **Step 6: Manual check**

Check that:
- the header shows the title, the camera name, Stats and the settings icon;
- at a 375px width the header does not overflow horizontally;
- if `backend/config.json` has 2 or more cameras, the camera tabs switch cameras (otherwise temporarily test by adding a second entry that points at the same node);
- the Live/Recordings tabs work and the status dot color follows the mode (live green, monitoring amber, recording red and pulsing);
- switching to Recordings closes the `/stream` request in devtools Network.

- [ ] **Step 7: Commit**

```bash
git add -A frontend
git commit -m "feat(frontend): port app shell to shadcn Tabs; remove legacy CSS

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 8: Documentation and final verification

**Files:**
- Modify: `CLAUDE.md` (repo root)

- [ ] **Step 1: Update CLAUDE.md**

Make these edits:

1. In **Tech Stack**, replace the `**Frontend**` line with:

```markdown
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, shadcn/ui (Radix primitives in `frontend/src/components/ui/`, added with `pnpm dlx shadcn@latest add <name>`), lucide-react icons
```

2. In **Frontend components**, replace the `App.tsx` bullet and add these bullets after `SettingsModal.tsx`:

```markdown
- **App.tsx**: Root layout, header, camera and Live/Recordings `Tabs`. Views render conditionally rather than through `TabsContent` so an inactive `LiveFeed` unmounts and closes its MJPEG connection
- **RecordingModal.tsx**: Recording playback `Dialog` with the detection strip and a nested frame-preview `Dialog`
- **DateRangePicker.tsx**: Wraps shadcn `Calendar mode="range"`; keeps the `from`/`to` string contract where `to` is the exclusive 00:00 bound of the day after the selected end
- Styling: Tailwind utilities only; stock shadcn neutral dark (`<html class="dark">`). The only custom tokens are `--status-live` / `--status-monitoring` / `--status-recording` in `src/index.css`
```

3. In **Recording pipeline**, the last bullet mentions that the detection strip is deferred. Change "in the recording modal" to "in `RecordingModal.tsx`".

- [ ] **Step 2: Clean build and bundle size comparison**

```bash
cd frontend && rm -rf dist && pnpm run build
gzip -c dist/assets/*.js | wc -c
gzip -c dist/assets/*.css | wc -c
```
Compare against the Task 1 baseline and write down the delta for the final report.

- [ ] **Step 3: Full-app smoke test**

From the repo root on the Pi run `make run`, then browse `http://<pi>:8000` and repeat the manual checks from Tasks 2–7 against the production build. Also confirm that no console errors or Radix accessibility warnings appear (for example "DialogContent requires a DialogTitle").

- [ ] **Step 4: Backend tests unaffected**

Run: `cd backend && uv run pytest -q`
Expected: pass. Nothing in the backend changed, so this only confirms the tree is sane.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: describe the shadcn frontend in CLAUDE.md

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```
