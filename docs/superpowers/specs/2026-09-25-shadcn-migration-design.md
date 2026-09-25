# Frontend migration to shadcn/ui

Date: 2026-09-25
Branch: `feat/shadcn-migration`

## Goal

Replace the hand-written CSS (`frontend/src/styles/*.css`, ~2,000 lines) and hand-rolled
interactive widgets with Tailwind CSS v4 + shadcn/ui. The app adopts stock shadcn dark
(neutral base color) and accepts visual changes. This is a view-layer change only: hooks,
the API layer, query keys, and media URL logic are untouched.

## Decisions

| Question | Decision |
| --- | --- |
| Scope | Full migration; every file in `src/styles/` is deleted by the end |
| Look | Stock shadcn dark, neutral base. Green/amber/red survive only as status tokens |
| Date picker | Replace `DateRangePicker` with shadcn `Calendar mode="range"` (react-day-picker v9); hover range-preview is dropped |
| React | Bump to React 19: current shadcn components pass `ref` as a plain prop and silently drop it under React 18 (Calendar keyboard focus breaks). The codebase has no React 19 blockers |
| Rollout | One branch, one commit per component; each commit deletes the CSS it obsoletes |

## Foundation

- Bump `react`, `react-dom`, `@types/react`, `@types/react-dom` to 19.
- Add `tailwindcss` and `@tailwindcss/vite`; register the plugin in `vite.config.ts`.
- Add `@/*` -> `./src/*` to `tsconfig.json` `paths` (no `baseUrl`; TypeScript 7 dropped it)
  and a matching `resolve.alias` in `vite.config.ts`.
- `pnpm dlx shadcn@latest init` with the neutral base color: creates `components.json`,
  `src/lib/utils.ts` (`cn`), and rewrites `src/index.css` with shadcn's tokens.
- Dark only: `<html class="dark">` in `index.html`. Delete `hooks/useTheme.ts` and its call
  site (it only ever held `"dark"`).
- Custom tokens, the only additions to shadcn's set: `--status-live` (green),
  `--status-monitoring` (amber), `--status-recording` (red), exposed to Tailwind via
  `@theme inline` so `bg-status-live` etc. work.
- Icons: `lucide-react` replaces all glyph/emoji icons (⚙ ⬇ ✕ ▶ ▽ ❚❚ 📷 📹).
- Components added via the CLI into `src/components/ui/`: button, dialog, tabs, switch,
  checkbox, slider, input, label, toggle-group, collapsible, calendar, badge, card,
  separator, skeleton.

## Component mapping

| Current | shadcn |
| --- | --- |
| Settings / Health / Recording modals + `useModalDialog` | `Dialog`; `hooks/useModalDialog.ts` is deleted |
| Buttons, icon buttons | `Button` (variants: default, outline, ghost, destructive; size `icon`) |
| Camera tabs, Live/Recordings tabs | `Tabs` + `TabsList` + `TabsTrigger` (no `TabsContent`, see below) |
| Settings checkboxes | `Switch` + `Label` |
| Recording multi-select checkboxes | `Checkbox` |
| Range inputs | `Slider` |
| Text / time inputs | `Input` + `Label` |
| Subject filter (all / human / cat) | `ToggleGroup type="single"` |
| Filter drawer | `Collapsible` |
| `DateRangePicker` | `Calendar mode="range"` + adapter (below) |
| Human / Cat badges, REC indicator | `Badge` |
| Health stat cards / sections | `Card` |
| Settings section dividers | `Separator` |

## Layout

### Header (`App.tsx`)

One row: "Cat Cam" + active camera name on the left; `Stats` (outline button) and a
settings icon button on the right. When `cameras.length > 1`, camera `Tabs` sit between
them and wrap to their own row on narrow screens via `flex-wrap`.

### Panel (`App.tsx`)

Live / Recordings as `Tabs` with the mode indicator (status dot + mode text, or
"connecting…") right-aligned in the same row. Content stays conditionally rendered as
today, not `TabsContent`, so an inactive `LiveFeed` unmounts and its MJPEG connection
closes. `active={!selectedRecording}` is unchanged.

### Recording modal (new `components/RecordingModal.tsx`)

Extracted from `App.tsx` while being rewritten. Props: `recording`, `baseUrl`,
`onClose`. It owns `videoReady`, `previewFrame`, and the detections query. It is a `Dialog`
with `max-w-4xl`, near full screen on mobile. The header holds the timestamp title and a
ghost download icon button (`<a download>` via `asChild`). The body holds a full-width
`<video>`, then a horizontally scrolling detection strip: frame thumbnail buttons with a
time label and small Human/Cat `Badge`s holding the existing `/human.jpeg`, `/cat.jpeg`
icons.

The manual `position: fixed` body scroll lock (`useLayoutEffect` in `App.tsx`) is deleted.
Radix Dialog locks scrolling itself (react-remove-scroll). Final verification must confirm
that the list scroll position survives opening and closing a recording on iOS Safari.

Preserved exactly:
- Detection strip renders only after `<video>` fires `canplay` or `onError`.
- Strip images keep `loading="lazy"` and `decoding="async"`.
- `key={recording.id}` on `<video>`.

Detection frame preview: a second `Dialog` nested inside the recording dialog. It is
borderless, with the image centered on a dark overlay; clicking the backdrop closes it.
Escape closes the preview first, then the recording.

### Settings modal

`Dialog` with a scrollable body (`max-h-[85vh]`, `overflow-y-auto`). The five sections
(Motion Detection, Camera, Recording, Notifications, Streaming) have small uppercase muted
headings and `Separator` between them. Each slider row shows the label and formatted value
on one line with the `Slider` below. `Slider` is array-valued, so it is wrapped as
`value={[v]}` / `onValueChange={([v]) => ...}`. Each toggle row is a `Label` plus a `Switch`.
Text and time inputs use `Input`. Errors appear in a `text-destructive` line above the
`DialogFooter`, which holds Cancel (outline) and Save (default, "Saving…" while pending).
The existing state and validation logic is untouched.

### Health modal

`Dialog` with `max-w-3xl`. Stat `Card` grid, 2 columns on mobile and 4 at `md`, followed
by section `Card`s. Existing data rendering is untouched.

### Recording list

- Header: title, "updating…" muted note, filter `Button` (outline, lucide `Filter`
  icon, small dot when a filter is active), Edit toggle.
- Filter drawer (`Collapsible`): subject `ToggleGroup`; outline buttons for the Today /
  Yesterday / Last 7 / Last 30 presets; `Calendar`; Apply and Clear actions.
- Rows: 80px thumbnail (`loading="lazy"`, `recordingThumbnailUrl` with its `?v=` key
  unchanged), time and meta, badges, lucide `Play` affordance. Edit mode adds a
  `Checkbox` per row, and selected rows use `bg-destructive/10 border-destructive/60`.
  Bulk delete is a `destructive` Button. "Select all" is a ghost button.
- Loading / empty states: muted text. Loading more: `Skeleton` rows.

### Date range adapter

`DateRangePicker.tsx` keeps its `{ from, to, onChange }` props and string contract. `from`
is `YYYY-MM-DDT00:00`; `to` is the exclusive bound at 00:00 of the day after the selected
end. A `to` with a non-midnight time is treated as that day. The existing
`fromExternal` / `toExternal` helpers stay and convert to and from react-day-picker's
`DateRange`. The grid, navigation, and hover code are deleted. The summary line
("Mar 3 — Mar 5 (3 days)") and the Clear button stay above the calendar.

### Live feed

The MJPEG `<img>` keeps its exact attributes and lifecycle; only its classes change. The
overlay REC indicator becomes a red `Badge`. The toolbar is a row of outline icon
`Button`s: lucide `Pause`, `Camera`, and a record button that is `destructive` while
recording and disabled as today. The paused state is a centered default `Button` to resume.

## Out of scope

- Light mode, theme toggle.
- Any change to hooks (other than deleting `useTheme` / `useModalDialog`), `api/`, `types.ts`, backend, or caching behavior.
- New frontend test infrastructure.

## Rollout (commit order)

1. Foundation: Tailwind, alias, shadcn init, `ui/` components, `dark` class; delete `useTheme`.
2. SettingsModal.
3. HealthModal.
4. RecordingModal extraction + nested preview dialog; delete `useModalDialog`.
5. RecordingList + DateRangePicker.
6. LiveFeed.
7. Header / panel / app shell; delete remaining `src/styles/` and the old `index.css` imports.
8. Update `CLAUDE.md` frontend notes where they reference files that moved.

Between commits the page may look partly broken because Tailwind preflight is active
before every component is ported. Every commit must pass `pnpm run build`.

## Verification

- `cd frontend && pnpm run build` passes (tsc + vite) at every commit.
- Final: `make run`, then click through the live feed (pause, resume, snapshot, record),
  the recordings list (filter, date range, edit, bulk delete, open a recording, the
  detection strip, the frame preview, Escape ordering), settings (edit, save, validation
  error), stats, and multi-camera tabs if configured.
- Compare `dist/assets/*.js` gzip size before and after and report the delta. The app is
  served from a Pi over Tailscale, so a large increase is worth flagging.
