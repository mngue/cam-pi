# Theme Toggle Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a dark/Win95 theme toggle button to the header, persisted to localStorage, using CSS custom properties.

**Architecture:** Two `[data-theme]` blocks at the top of `index.css` define all theme-specific values as CSS variables. A `useTheme` hook manages state and sets `document.documentElement.dataset.theme`. A blocking script in `index.html` prevents flash-of-wrong-theme on load.

**Tech Stack:** CSS custom properties, React 18, TypeScript, localStorage.

---

### Task 1: Add anti-flash script to index.html

**Files:**
- Modify: `frontend/index.html`

**Step 1: Add blocking script before `</head>`**

```html
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
    <title>Cat Cam</title>
    <script>
      document.documentElement.dataset.theme =
        localStorage.getItem('theme') || 'dark';
    </script>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

**Step 2: Commit**

```bash
git add frontend/index.html
git commit -m "feat: add anti-flash theme script to index.html"
```

---

### Task 2: Create useTheme hook

**Files:**
- Create: `frontend/src/hooks/useTheme.ts`

**Step 1: Create hooks directory and file**

```bash
mkdir -p frontend/src/hooks
```

Write `frontend/src/hooks/useTheme.ts`:

```ts
import { useEffect, useState } from 'react';

export type Theme = 'dark' | 'win95';

export function useTheme() {
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem('theme') as Theme) ?? 'dark'
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('theme', theme);
  }, [theme]);

  const toggle = () => setTheme(t => (t === 'dark' ? 'win95' : 'dark'));

  return { theme, toggle };
}
```

**Step 2: Commit**

```bash
git add frontend/src/hooks/useTheme.ts
git commit -m "feat: add useTheme hook"
```

---

### Task 3: Rewrite index.css with theme variables

**Files:**
- Modify: `frontend/src/index.css` (full replacement)

**Step 1: Replace entire file contents**

Write the following to `frontend/src/index.css`:

```css
/* =============================================
   THEME VARIABLES
   ============================================= */

[data-theme="dark"] {
  --font: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --font-size: 1rem;
  --font-size-sm: 0.875rem;

  --bg: #1a1a1a;
  --bg-elevated: #2a2a2a;
  --bg-input: #222222;
  --text: #ffffff;
  --text-muted: #888888;
  --accent: #22c55e;
  --accent-bg: #1a3a1a;
  --error: #ef4444;

  --radius: 6px;
  --radius-lg: 8px;
  --radius-xl: 12px;

  --app-pad: 1rem;
  --layout-gap: 1.5rem;

  --header-bg: transparent;
  --header-color: #ffffff;
  --header-pad: 1rem 0;
  --header-border: 1px solid #333333;
  --header-h1-size: 1.5rem;

  --btn-bg: #2a2a2a;
  --btn-bg-hover: #444444;
  --btn-color: #ffffff;
  --btn-color-muted: #888888;
  --btn-border-color: #444444;
  --btn-border-color-hover: #555555;
  --btn-border-color-active: #22c55e;
  --btn-shadow: none;
  --btn-shadow-active: none;
  --btn-transition: color 0.2s, background 0.2s, border-color 0.2s;

  --delete-bg: #dc2626;
  --delete-bg-hover: #b91c1c;
  --delete-color: #ffffff;

  --dot-size: 10px;
  --dot-radius: 50%;
  --dot-border: none;
  --dot-live: #22c55e;
  --dot-live-shadow: 0 0 8px #22c55e;
  --dot-monitoring: #eab308;
  --dot-recording: #ef4444;

  --feed-border-width: 0px;
  --feed-border-color: transparent;
  --feed-shadow: none;

  --modal-bg: #1a1a1a;
  --modal-border-color: transparent;
  --modal-shadow: none;
  --modal-outer-shadow: none;
  --modal-header-bg: #1a1a1a;
  --modal-header-border: 1px solid #333333;

  --modal-close-bg: transparent;
  --modal-close-border: none;
  --modal-close-border-color: transparent;
  --modal-close-shadow: none;
  --modal-close-color: #888888;
  --modal-close-size: 1.25rem;
  --modal-close-w: auto;
  --modal-close-h: auto;

  --input-bg: #222222;
  --input-color: #dddddd;
  --input-border-width: 1px;
  --input-border-color: #555555;
  --input-shadow: none;
  --input-radius: 4px;
  --input-pad: 6px 8px;

  --section-h4-color: #888888;
  --section-h4-transform: uppercase;
  --section-h4-spacing: 0.05em;
  --section-h4-border: none;
  --section-bottom-border: 1px solid #333333;

  --accent-input: #22c55e;
  --recording-hover-bg: #333333;
  --recording-selected-bg: #dc2626;
  --recording-selected-border: #dc2626;
  --recording-selected-color: #ffffff;
  --thumbnail-border: none;
  --thumbnail-radius: 4px;
  --filter-dot-bg: #22c55e;
  --filter-dot-radius: 50%;
  --filter-btn-color: #888888;
  --filter-btn-active: #22c55e;

  --icon-btn-bg: transparent;
  --icon-btn-border: none;
  --icon-btn-border-color: transparent;
  --icon-btn-shadow: none;
  --icon-btn-color: #888888;
  --icon-btn-color-hover: #ffffff;
}

[data-theme="win95"] {
  --font: 'Tahoma', 'MS Sans Serif', Arial, sans-serif;
  --font-size: 11px;
  --font-size-sm: 11px;

  --bg: #c0c0c0;
  --bg-elevated: #c0c0c0;
  --bg-input: #ffffff;
  --text: #000000;
  --text-muted: #444444;
  --accent: #000080;
  --accent-bg: #000080;
  --error: #cc0000;

  --radius: 0px;
  --radius-lg: 0px;
  --radius-xl: 0px;

  --app-pad: 4px;
  --layout-gap: 4px;

  --header-bg: #000080;
  --header-color: #ffffff;
  --header-pad: 3px 4px;
  --header-border: none;
  --header-h1-size: 11px;

  --btn-bg: #c0c0c0;
  --btn-bg-hover: #c0c0c0;
  --btn-color: #000000;
  --btn-color-muted: #444444;
  --btn-border-color: #ffffff #808080 #808080 #ffffff;
  --btn-border-color-hover: #ffffff #808080 #808080 #ffffff;
  --btn-border-color-active: #808080 #ffffff #ffffff #808080;
  --btn-shadow: inset -1px -1px #000000, inset 1px 1px #dfdfdf;
  --btn-shadow-active: inset -1px -1px #dfdfdf, inset 1px 1px #000000;
  --btn-transition: none;

  --delete-bg: #c0c0c0;
  --delete-bg-hover: #d4d0c8;
  --delete-color: #000000;

  --dot-size: 8px;
  --dot-radius: 0px;
  --dot-border: 1px solid #808080;
  --dot-live: #00aa00;
  --dot-live-shadow: none;
  --dot-monitoring: #aaaa00;
  --dot-recording: #cc0000;

  --feed-border-width: 2px;
  --feed-border-color: #808080 #ffffff #ffffff #808080;
  --feed-shadow: inset 1px 1px #000000;

  --modal-bg: #c0c0c0;
  --modal-border-color: #ffffff #808080 #808080 #ffffff;
  --modal-shadow: inset -1px -1px #000000, inset 1px 1px #dfdfdf;
  --modal-outer-shadow: 2px 2px 0 #000000;
  --modal-header-bg: #000080;
  --modal-header-border: none;

  --modal-close-bg: #c0c0c0;
  --modal-close-border: 1px solid;
  --modal-close-border-color: #ffffff #808080 #808080 #ffffff;
  --modal-close-shadow: inset -1px -1px #000000, inset 1px 1px #dfdfdf;
  --modal-close-color: #000000;
  --modal-close-size: 11px;
  --modal-close-w: 16px;
  --modal-close-h: 14px;

  --input-bg: #ffffff;
  --input-color: #000000;
  --input-border-width: 2px;
  --input-border-color: #808080 #ffffff #ffffff #808080;
  --input-shadow: inset 1px 1px #000000;
  --input-radius: 0px;
  --input-pad: 2px 4px;

  --section-h4-color: #000000;
  --section-h4-transform: none;
  --section-h4-spacing: 0;
  --section-h4-border: 1px solid #808080;
  --section-bottom-border: 1px solid #808080;

  --accent-input: #000080;
  --recording-hover-bg: #d4d0c8;
  --recording-selected-bg: #000080;
  --recording-selected-border: #000080;
  --recording-selected-color: #ffffff;
  --thumbnail-border: 1px solid #808080;
  --thumbnail-radius: 0px;
  --filter-dot-bg: #000080;
  --filter-dot-radius: 0px;
  --filter-btn-color: #000000;
  --filter-btn-active: #000080;

  --icon-btn-bg: #c0c0c0;
  --icon-btn-border: 1px solid;
  --icon-btn-border-color: #ffffff #808080 #808080 #ffffff;
  --icon-btn-shadow: inset -1px -1px #000000, inset 1px 1px #dfdfdf;
  --icon-btn-color: #000000;
  --icon-btn-color-hover: #000000;
}

/* =============================================
   BASE
   ============================================= */

* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: var(--font);
  font-size: var(--font-size);
  background: var(--bg);
  color: var(--text);
  min-height: 100vh;
}

.app {
  max-width: 1200px;
  margin: 0 auto;
  padding: var(--app-pad);
}

.main-layout {
  display: flex;
  gap: var(--layout-gap);
}

.main-feed {
  flex: 1;
  min-width: 0;
}

.main-recordings {
  width: 360px;
  flex-shrink: 0;
  max-height: calc(100vh - 6rem);
  overflow-y: auto;
}

@media (max-width: 768px) {
  .main-layout {
    flex-direction: column;
  }
  .main-recordings {
    width: 100%;
    max-height: none;
    overflow-y: visible;
  }
}

/* =============================================
   HEADER
   ============================================= */

header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--layout-gap);
  padding: var(--header-pad);
  background: var(--header-bg);
  color: var(--header-color);
  border-bottom: var(--header-border);
}

header h1 {
  font-size: var(--header-h1-size);
  font-weight: bold;
  color: var(--header-color);
}

.camera-tabs {
  display: flex;
  gap: 0.5rem;
}

.camera-tab {
  padding: 0.4rem 0.75rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--btn-color-muted);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.camera-tab:hover {
  color: var(--btn-color);
  border-color: var(--btn-border-color-hover);
}

.camera-tab.active {
  color: var(--btn-color);
  background: var(--accent-bg);
  border-color: var(--btn-border-color-active);
  box-shadow: var(--btn-shadow-active);
}

/* =============================================
   LIVE FEED
   ============================================= */

.live-feed {
  margin-bottom: 2rem;
}

.feed-header {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 0.5rem;
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--text);
  text-transform: capitalize;
}

[data-theme="win95"] .status-indicator {
  background: var(--bg);
  padding: 2px 4px;
  border: 1px solid;
  border-color: #808080 #ffffff #ffffff #808080;
}

.dot {
  width: var(--dot-size);
  height: var(--dot-size);
  border-radius: var(--dot-radius);
  border: var(--dot-border);
}

.dot.live {
  background: var(--dot-live);
  box-shadow: var(--dot-live-shadow);
}

.dot.monitoring {
  background: var(--dot-monitoring);
}

.dot.recording {
  background: var(--dot-recording);
  animation: pulse 1s infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}

.feed-container {
  background: #000;
  border: var(--feed-border-width) solid;
  border-color: var(--feed-border-color);
  box-shadow: var(--feed-shadow);
  border-radius: var(--radius-lg);
  overflow: hidden;
}

.feed-live {
  position: relative;
  width: 100%;
  height: 100%;
  cursor: pointer;
}

.feed-image {
  width: 100%;
  display: block;
}

.feed-pause-hint {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 3rem;
  color: rgba(255, 255, 255, 0.8);
  background: rgba(0, 0, 0, 0.3);
  opacity: 0;
  transition: opacity 0.2s;
}

.feed-live:hover .feed-pause-hint {
  opacity: 1;
}

.feed-error {
  color: var(--error);
  padding: 2rem;
}

.feed-paused {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  padding: 3rem 0;
  background: var(--bg);
}

.resume-button {
  padding: 0.75rem 1.5rem;
  font-size: var(--font-size);
  font-family: var(--font);
  font-weight: 500;
  color: var(--btn-color);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius-lg);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.resume-button:hover {
  background: var(--btn-bg-hover);
}

.resume-button:active {
  border-color: var(--btn-border-color-active);
  box-shadow: var(--btn-shadow-active);
}

.feed-toolbar {
  display: flex;
  justify-content: center;
  gap: 1rem;
  padding: 0.5rem;
  background: var(--bg-elevated);
  border-radius: 0 0 var(--radius-lg) var(--radius-lg);
}

.toolbar-button {
  padding: 0.5rem 1.25rem;
  font-size: 1.25rem;
  color: var(--btn-color);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.toolbar-button:hover {
  background: var(--btn-bg-hover);
}

.toolbar-button:active {
  border-color: var(--btn-border-color-active);
  box-shadow: var(--btn-shadow-active);
}

/* =============================================
   RECORDINGS
   ============================================= */

.recordings {
  margin-top: 0;
}

.recordings-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
}

.recordings-header h2 {
  font-size: 1.25rem;
  color: var(--text);
}

[data-theme="win95"] .recordings-header h2 {
  font-size: 11px;
  font-weight: bold;
}

.recordings-header-actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.edit-button {
  padding: 0.3rem 0.6rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--btn-color-muted);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.edit-button:hover {
  color: var(--btn-color);
  border-color: var(--btn-border-color-hover);
}

.edit-button.active {
  color: var(--accent);
  border-color: var(--btn-border-color-active);
  box-shadow: var(--btn-shadow-active);
}

[data-theme="win95"] .edit-button.active {
  color: var(--btn-color);
}

.delete-button {
  padding: 0.4rem 0.75rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--delete-color);
  background: var(--delete-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.delete-button:hover {
  background: var(--delete-bg-hover);
}

.delete-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

[data-theme="dark"] .delete-button {
  border: none;
}

.select-all-button {
  display: block;
  width: 100%;
  padding: 0.5rem;
  margin-bottom: 0.5rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--btn-color-muted);
  background: var(--btn-bg);
  border: 1px dashed;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  cursor: pointer;
  transition: var(--btn-transition);
}

.select-all-button:hover {
  color: var(--btn-color);
  border-color: var(--btn-border-color-hover);
}

[data-theme="win95"] .select-all-button {
  border-style: solid;
}

.recordings-loading,
.recordings-empty {
  color: var(--text-muted);
  padding: 1rem;
  text-align: center;
}

.recording-list {
  list-style: none;
}

.recording-item {
  margin-bottom: 0.5rem;
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

[data-theme="win95"] .recording-item {
  margin-bottom: 2px;
  gap: 2px;
}

.recording-item.selected .recording-button {
  border-color: var(--recording-selected-border);
  background: var(--recording-selected-bg);
  color: var(--recording-selected-color);
}

.recording-checkbox {
  display: flex;
  align-items: center;
  cursor: pointer;
}

.recording-checkbox input {
  width: 18px;
  height: 18px;
  cursor: pointer;
  accent-color: var(--accent);
}

[data-theme="win95"] .recording-checkbox input {
  width: 13px;
  height: 13px;
}

.recording-button {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 0.75rem 1rem;
  background: var(--bg-elevated);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius-lg);
  box-shadow: var(--btn-shadow);
  color: var(--text);
  cursor: pointer;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  transition: var(--btn-transition);
}

.recording-button:hover {
  background: var(--recording-hover-bg);
}

[data-theme="win95"] .recording-button {
  gap: 8px;
  padding: 4px 8px;
}

.recording-icon {
  font-size: 1.5rem;
}

.recording-thumbnail {
  width: 80px;
  height: 60px;
  object-fit: cover;
  border-radius: var(--thumbnail-radius);
  border: var(--thumbnail-border);
  flex-shrink: 0;
}

[data-theme="win95"] .recording-thumbnail {
  width: 64px;
  height: 48px;
}

.recording-info {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
}

.recording-time {
  font-weight: 500;
}

.recording-meta {
  font-size: var(--font-size-sm);
  color: var(--text-muted);
}

.recording-play {
  font-size: 1.25rem;
  color: var(--text-muted);
}

[data-theme="win95"] .recording-play {
  font-size: 11px;
}

/* =============================================
   MODAL
   ============================================= */

.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.8);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1rem;
  z-index: 100;
}

.modal {
  background: var(--modal-bg);
  border: 1px solid;
  border-color: var(--modal-border-color);
  box-shadow: var(--modal-shadow), var(--modal-outer-shadow);
  border-radius: var(--radius-xl);
  overflow: hidden;
  max-width: 100%;
  max-height: 100%;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 1rem;
  background: var(--modal-header-bg);
  border-bottom: var(--modal-header-border);
}

[data-theme="win95"] .modal-header {
  padding: 3px 4px;
}

.modal-header h3 {
  font-size: var(--font-size);
  font-family: var(--font);
  color: var(--header-color);
}

.modal-header button {
  background: var(--modal-close-bg);
  border: var(--modal-close-border);
  border-color: var(--modal-close-border-color);
  box-shadow: var(--modal-close-shadow);
  color: var(--modal-close-color);
  font-size: var(--modal-close-size);
  font-weight: bold;
  cursor: pointer;
  width: var(--modal-close-w);
  height: var(--modal-close-h);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  line-height: 1;
  border-radius: var(--radius);
}

.modal-video {
  max-width: 100%;
  max-height: 70vh;
  display: block;
}

/* =============================================
   FILTER
   ============================================= */

.filter-button {
  background: none;
  border: none;
  color: var(--filter-btn-color);
  font-size: 1.1rem;
  cursor: pointer;
  padding: 0.1rem 0.3rem;
  position: relative;
  vertical-align: middle;
  margin-left: 0.5rem;
  transition: var(--btn-transition);
}

.filter-button:hover {
  color: var(--accent);
}

.filter-button.active {
  color: var(--filter-btn-active);
}

.filter-dot {
  position: absolute;
  top: 0;
  right: 0;
  width: 6px;
  height: 6px;
  background: var(--filter-dot-bg);
  border-radius: var(--filter-dot-radius);
}

.filter-modal {
  width: 100%;
  max-width: 360px;
}

.filter-modal-body {
  padding: 1rem;
  background: var(--modal-bg);
}

[data-theme="win95"] .filter-modal-body {
  padding: 8px;
}

.filter-section {
  margin-bottom: 1rem;
}

.filter-section h4 {
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--section-h4-color);
  text-transform: var(--section-h4-transform);
  letter-spacing: var(--section-h4-spacing);
  font-weight: bold;
  margin-bottom: 0.5rem;
  border-bottom: var(--section-h4-border);
  padding-bottom: 2px;
}

.filter-presets {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.filter-preset {
  background: var(--btn-bg);
  color: var(--btn-color);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  padding: 6px 12px;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  cursor: pointer;
  transition: var(--btn-transition);
}

.filter-preset:hover {
  background: var(--recording-hover-bg);
}

.filter-range {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.filter-range label {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--text-muted);
}

.filter-range input[type="datetime-local"] {
  flex: 1;
  background: var(--input-bg);
  color: var(--input-color);
  border: var(--input-border-width) solid;
  border-color: var(--input-border-color);
  box-shadow: var(--input-shadow);
  border-radius: var(--input-radius);
  padding: var(--input-pad);
  font-size: var(--font-size-sm);
  font-family: var(--font);
}

.filter-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.5rem;
  margin-top: 0.75rem;
}

.filter-modal-cancel,
.filter-modal-save {
  padding: 0.4rem 0.75rem;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  border-radius: var(--radius);
  cursor: pointer;
}

.filter-modal-cancel {
  color: var(--btn-color);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  box-shadow: var(--btn-shadow);
}

.filter-modal-save {
  background: var(--accent);
  border: none;
  color: #000;
  font-weight: 500;
}

[data-theme="win95"] .filter-modal-save {
  background: var(--btn-bg);
  color: var(--btn-color);
  border: 1px solid;
  border-color: var(--btn-border-color);
  box-shadow: var(--btn-shadow);
  font-weight: normal;
}

.filter-clear {
  width: 100%;
  background: var(--btn-bg);
  color: var(--btn-color);
  border: 1px solid;
  border-color: var(--btn-border-color);
  border-radius: var(--radius);
  box-shadow: var(--btn-shadow);
  padding: 8px;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  cursor: pointer;
  transition: var(--btn-transition);
}

.filter-clear:hover {
  background: var(--recording-hover-bg);
}

/* =============================================
   SETTINGS
   ============================================= */

.settings-modal {
  width: 100%;
  max-width: 480px;
}

.settings-body {
  padding: 1rem;
  max-height: 70vh;
  overflow-y: auto;
  background: var(--modal-bg);
}

[data-theme="win95"] .settings-body {
  padding: 8px;
}

.settings-section {
  margin-bottom: 1.5rem;
}

.settings-section h4 {
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--section-h4-color);
  text-transform: var(--section-h4-transform);
  letter-spacing: var(--section-h4-spacing);
  font-weight: bold;
  margin-bottom: 0.75rem;
  border-bottom: var(--section-h4-border);
  padding-bottom: 2px;
}

.settings-toggle,
.settings-range,
.settings-input {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0.5rem 0;
  font-size: var(--font-size-sm);
  font-family: var(--font);
  color: var(--text);
}

.settings-range {
  flex-direction: column;
  align-items: stretch;
  gap: 0.25rem;
}

.settings-range span {
  display: flex;
  justify-content: space-between;
}

.settings-range input[type="range"] {
  width: 100%;
  accent-color: var(--accent-input);
}

.settings-input input[type="text"] {
  background: var(--input-bg);
  border: var(--input-border-width) solid;
  border-color: var(--input-border-color);
  box-shadow: var(--input-shadow);
  border-radius: var(--input-radius);
  color: var(--input-color);
  padding: var(--input-pad);
  font-size: var(--font-size-sm);
  font-family: var(--font);
  width: 180px;
}

.settings-toggle input[type="checkbox"] {
  width: 18px;
  height: 18px;
  accent-color: var(--accent-input);
}

[data-theme="win95"] .settings-toggle input[type="checkbox"] {
  width: 13px;
  height: 13px;
}

.settings-error {
  color: var(--error);
  font-size: var(--font-size-sm);
  padding: 0.5rem 0;
}

.settings-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.5rem;
  padding-top: 1rem;
  border-top: var(--section-bottom-border);
}

.settings-cancel,
.settings-save {
  padding: 0.5rem 1rem;
  border-radius: var(--radius);
  font-size: var(--font-size-sm);
  font-family: var(--font);
  cursor: pointer;
}

.settings-cancel {
  color: var(--btn-color);
  background: var(--btn-bg);
  border: 1px solid;
  border-color: var(--btn-border-color);
  box-shadow: var(--btn-shadow);
}

.settings-save {
  background: var(--accent);
  border: none;
  color: #000;
  font-weight: 500;
}

[data-theme="win95"] .settings-save {
  background: var(--btn-bg);
  color: var(--btn-color);
  border: 1px solid;
  border-color: var(--btn-border-color);
  box-shadow: var(--btn-shadow);
  font-weight: normal;
}

.settings-save:disabled {
  opacity: 0.5;
}

/* =============================================
   ICON BUTTONS (gear, theme toggle)
   ============================================= */

.settings-gear,
.theme-toggle {
  background: var(--icon-btn-bg);
  border: var(--icon-btn-border);
  border-color: var(--icon-btn-border-color);
  box-shadow: var(--icon-btn-shadow);
  color: var(--icon-btn-color);
  cursor: pointer;
  padding: 0.25rem 0.4rem;
  border-radius: var(--radius);
  transition: var(--btn-transition);
  line-height: 1;
  font-family: var(--font);
}

.settings-gear {
  font-size: 1.25rem;
}

.theme-toggle {
  font-size: 0.75rem;
  font-weight: bold;
}

.settings-gear:hover,
.theme-toggle:hover {
  color: var(--icon-btn-color-hover);
}

[data-theme="win95"] .settings-gear:active,
[data-theme="win95"] .theme-toggle:active {
  border-color: var(--btn-border-color-active);
  box-shadow: var(--btn-shadow-active);
}
```

**Step 2: Verify file was written, check line count**

```bash
wc -l frontend/src/index.css
```

Expected: ~580 lines.

**Step 3: Commit**

```bash
git add frontend/src/index.css
git commit -m "feat: refactor CSS to theme variables (dark + win95)"
```

---

### Task 4: Add theme toggle button to App.tsx

**Files:**
- Modify: `frontend/src/App.tsx`

**Step 1: Add useTheme import and hook call**

In `App.tsx`, add the import at the top:

```ts
import { useTheme } from "./hooks/useTheme";
```

Add the hook call inside the `App` function (after the existing `useState` calls):

```ts
const { theme, toggle } = useTheme();
```

**Step 2: Add toggle button in header JSX**

The current header JSX is:
```tsx
<header>
  <h1>Cat Cam</h1>
  {cameras.length > 1 && (
    <nav className="camera-tabs">...</nav>
  )}
  <button className="settings-gear" onClick={() => setShowSettings(true)}>&#x2699;</button>
</header>
```

Replace with:
```tsx
<header>
  <h1>Cat Cam</h1>
  {cameras.length > 1 && (
    <nav className="camera-tabs">
      {cameras.map((cam) => (
        <button
          key={cam.id}
          className={`camera-tab ${activeCamera?.id === cam.id ? "active" : ""}`}
          onClick={() => {
            setActiveCamera(cam);
            setSelectedRecording(null);
          }}
        >
          {cam.name}
        </button>
      ))}
    </nav>
  )}
  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
    <button className="theme-toggle" onClick={toggle} title="Toggle theme">
      {theme === "dark" ? "95" : "☾"}
    </button>
    <button className="settings-gear" onClick={() => setShowSettings(true)}>&#x2699;</button>
  </div>
</header>
```

**Step 3: Verify the app builds**

```bash
cd frontend && npm run build 2>&1 | tail -5
```

Expected: no TypeScript errors, build succeeds.

**Step 4: Commit**

```bash
git add frontend/src/App.tsx frontend/src/hooks/useTheme.ts
git commit -m "feat: add theme toggle button to header"
```
