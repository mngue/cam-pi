# Windows 95 Theme Design

**Date:** 2026-02-24
**Scope:** CSS-only reskin of `frontend/src/index.css`

## Goal

Restyle the Cat Cam UI to look like a Windows 95 application — same layout and structure, different visual appearance.

## Design

### Colors
- Body background: `#c0c0c0` (classic Win95 silver)
- Inset/panel areas: `#808080` darker gray
- Header/title bars: `#000080` navy blue with white text
- Text: `#000000` black on light backgrounds
- Accent (active states): `#000080` navy replaces green

### Typography
- Font stack: `'Tahoma', 'MS Sans Serif', Arial, sans-serif`
- Status indicators keep their semantic colors (red/yellow/green)

### Borders & Depth
- **Raised** (buttons, panels): `border-top/left: #ffffff; border-bottom/right: #808080` with outer `#000` edge
- **Sunken** (inputs, feed container, recording items): inverted border colors
- Modal dialogs: Win95 window chrome — navy title bar, gray body

### Elements
- Header → navy title bar strip
- Camera tab buttons → raised Win95 buttons, active = pressed/sunken
- Feed container → sunken inset panel
- Recording items → raised button style
- Modals → Win95 dialog: navy title bar + `[X]`, gray content area
- All border-radius removed (Win95 had no rounded corners)
- Transitions removed (Win95 was instant)

## Files Changed
- `frontend/src/index.css` — full replacement of colors, fonts, borders
