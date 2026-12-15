# Build podcast discovery table

**Type:** AFK

## What to build

Expose cached audio metadata, duration, sampled file fingerprint, and
creation-time freshness through the library API. Replace the podcast folder
tree with a responsive PrimeVue DataTable for discovery and inspection.

## Acceptance criteria

- [ ] Cache metadata in memory by path, size, and modification time.
- [ ] Expose normalized fields, text tags, technical properties, duration,
      sampled SHA-256 fingerprint, and creation time with modification fallback.
- [ ] Exclude binary artwork while reporting its presence and type.
- [ ] Show expansion, status, title, source/show, added date, duration, and
      overflow actions.
- [ ] Support search, searchable source multi-select, status and hide-played
      filters, sortable core columns, and 25/50/100 pagination.
- [ ] Persist filter, sort, and page-size preferences.
- [ ] Stack rows on mobile and expand metadata inline.
- [ ] Fall back to filename/folder values and show inline warnings for unreadable metadata.
- [ ] Show a small green dot beside titles added within 24 hours.
- [ ] Display `New` below one hour, floored hours below one day, floored days
      through seven days, and local `YYYY-MM-DD` afterward.

## Blocked by

- [01 - Migrate dashboard shell to PrimeVue CDN](01-primevue-dashboard-shell.md)
