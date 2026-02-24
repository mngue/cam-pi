# Date/Time Range Filtering for Recordings

## Summary

Add a filter bar with datetime range inputs and quick presets (Today, Yesterday, Last 7 days, Last 30 days) above the recording list. Backend gains an `after` param to complement existing `before`. Zero new dependencies.

## Backend

`GET /recordings` gains `after` (string, optional) query param. When set, filters to recordings with `timestamp > after`. Combined with `before`, returns recordings in range `after < timestamp < before`. Infinite scroll cursor continues to work within filtered range.

## Frontend

Filter bar between "Recordings" header and list:
- Two `<input type="datetime-local">` fields (From / To)
- Preset buttons: Today, Yesterday, Last 7 days, Last 30 days
- Clear button to remove filter
- Presets populate the from/to inputs
- Setting a filter resets the list and fetches first page with filter params
- Infinite scroll, 30s polling, select all, and delete all respect the active filter
- Filter state is local, not persisted
