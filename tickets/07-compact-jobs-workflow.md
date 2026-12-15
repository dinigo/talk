# Finish compact Jobs workflow

**Type:** AFK

## What to build

Present conversion processing as a simple mobile-first screen and connect job
state to navigation and completion feedback.

## Acceptance criteria

- [ ] Show one ordered list: running first, then queued, then failed.
- [ ] Preserve progress, queue position, failure details, and removal actions.
- [ ] Show the active, queued, and failed count on the Jobs navigation item.
- [ ] Do not auto-navigate or interrupt playback when a job completes.
- [ ] Show an actionable completion toast that can open or play the resulting media.
- [ ] Use PrimeVue empty and connection-error states that remain clear on mobile.

## Blocked by

- [01 - Migrate dashboard shell to PrimeVue CDN](01-primevue-dashboard-shell.md)
- [06 - Upgrade Add content batch conversion](06-batch-add-dialog.md)
