# Theme Toggle Design

**Date:** 2026-02-24
**Scope:** CSS custom properties theming system with dark/Win95 toggle

## Goal

Allow the user to switch between the original dark theme and the Windows 95 theme, with the preference persisted to localStorage.

## Architecture

### CSS: Custom Properties

`frontend/src/index.css` is refactored so all theme-specific values are CSS custom properties. Two `data-theme` blocks define the palettes:

```css
[data-theme="dark"] {
  --bg: #1a1a1a;
  --bg-elevated: #2a2a2a;
  --bg-input: #222;
  --text: #ffffff;
  --text-muted: #888;
  --border: #333;
  --border-focus: #555;
  --accent: #22c55e;
  --accent-bg: #1a3a1a;
  --danger: #dc2626;
  --danger-hover: #b91c1c;
  --radius: 6px;
  --radius-lg: 8px;
  --radius-xl: 12px;
  --font: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --font-size: 1rem;
  --btn-shadow: none;
  --btn-shadow-active: none;
  --btn-border-normal: var(--border);
  --btn-padding: 0.4rem 0.75rem;
  --header-bg: transparent;
  --header-border: var(--border);
  --header-text: #ffffff;
}

[data-theme="win95"] {
  --bg: #c0c0c0;
  --bg-elevated: #c0c0c0;
  --bg-input: #ffffff;
  --text: #000000;
  --text-muted: #444444;
  --border: #808080;
  --border-focus: #000080;
  --accent: #000080;
  --accent-bg: #000080;
  --danger: #c0c0c0;
  --danger-hover: #d4d0c8;
  --radius: 0px;
  --radius-lg: 0px;
  --radius-xl: 0px;
  --font: 'Tahoma', 'MS Sans Serif', Arial, sans-serif;
  --font-size: 11px;
  --btn-shadow: inset -1px -1px #000000, inset 1px 1px #dfdfdf;
  --btn-shadow-active: inset -1px -1px #dfdfdf, inset 1px 1px #000000;
  --btn-border-normal: #ffffff #808080 #808080 #ffffff;
  --btn-padding: 2px 8px;
  --header-bg: #000080;
  --header-border: none;
  --header-text: #ffffff;
}
```

All rules in the stylesheet use `var(--property)` instead of hardcoded values.

### Hook: `useTheme`

New file: `frontend/src/hooks/useTheme.ts`

```ts
export function useTheme() {
  const [theme, setTheme] = useState(() =>
    localStorage.getItem('theme') ?? 'dark'
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('theme', theme);
  }, [theme]);
  const toggle = () => setTheme(t => t === 'dark' ? 'win95' : 'dark');
  return { theme, toggle };
}
```

### App.tsx: Toggle Button in Header

`App.tsx` calls `useTheme()` and renders a small button in the header:
- Shows `"95"` when current theme is dark (clicking switches to Win95)
- Shows `"☾"` when current theme is win95 (clicking switches to dark)
- Button uses `.theme-toggle` CSS class styled for both themes

### Initial HTML

`index.html` gets a blocking script before `<body>` to read localStorage and set `data-theme` immediately, preventing flash of wrong theme:

```html
<script>
  document.documentElement.dataset.theme =
    localStorage.getItem('theme') || 'dark';
</script>
```

## Files Changed

- `frontend/src/index.css` — refactor to CSS custom properties, two theme blocks
- `frontend/src/hooks/useTheme.ts` — new hook
- `frontend/src/App.tsx` — add toggle button in header
- `frontend/index.html` — add anti-flash script
