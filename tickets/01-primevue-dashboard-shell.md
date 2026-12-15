# Migrate dashboard shell to PrimeVue CDN

**Type:** AFK

## What to build

Replace Pico and the locally vendored Vue runtime with CDN-loaded latest Vue,
PrimeVue, Aura, and PrimeIcons. Introduce mobile-first top navigation for
Podcasts, Books, Jobs, and Add while preserving all existing conversion, job,
library, toast, and native audio-player behavior.

Keep only minimal local CSS required for layout, sticky playback, freshness
indicators, and played-state styling.

## Acceptance criteria

- [ ] Load Vue, PrimeVue Aura, and PrimeIcons from CDN without a JavaScript build step.
- [ ] Remove Pico while preserving all existing features through PrimeVue components.
- [ ] Use compact navigation labels and icon-only presentation on narrow screens.
- [ ] Keep native audio controls in a PrimeVue-styled sticky player shell.
- [ ] Pass the existing targeted web tests.

## Blocked by

None - can start immediately.
