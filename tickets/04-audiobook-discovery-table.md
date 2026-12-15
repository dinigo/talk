# Build expandable audiobook table

**Type:** AFK

## What to build

Replace the audiobook folder tree with a responsive PrimeVue DataTable containing
one row per book and expandable chapter rows. Reuse the metadata cache and
represent each book as a sortable, filterable library container.

## Acceptance criteria

- [ ] Show status, title, author, added date, chapter count, total duration, and actions.
- [ ] Sort by title, author, added date, chapter count, and total duration.
- [ ] Support text search, author multi-select, played-state filtering,
      hide-completed, and 25/50/100 pagination.
- [ ] Persist filter, sort, and page-size preferences.
- [ ] Use folder creation time with folder modification fallback for freshness.
- [ ] Expand books into track-ordered chapters with inline chapter metadata and book tags.
- [ ] Stack rows on mobile and degrade gracefully when metadata is unavailable.
- [ ] Expand books by clicking their titles and prepare chapter titles as playback targets.

## Blocked by

- [01 - Migrate dashboard shell to PrimeVue CDN](01-primevue-dashboard-shell.md)
- [02 - Build podcast discovery table](02-podcast-discovery-table.md)
