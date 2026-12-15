# Track podcast listening history and queues

**Type:** AFK

## What to build

Use sampled fingerprints as browser-local podcast listening identities. Resume
episodes, calculate played state, support manual overrides, and queue the
currently visible episodes in their filtered and sorted order.

## Acceptance criteria

- [ ] Store resume, furthest, duration, and a sticky manual played override per fingerprint.
- [ ] Migrate the legacy `readify.player` value once when its path still resolves.
- [ ] Treat an episode as played at 95% or with no more than five minutes remaining.
- [ ] Keep manual played state separate from measured progress.
- [ ] Grey and filter played rows correctly.
- [ ] Play an episode by clicking its title; keep other actions in the overflow menu.
- [ ] Play All starts with the first unplayed row in current filtered/sorted order,
      or the first row when all are played.
- [ ] Share progress between identical fingerprints after rename or copy.

## Blocked by

- [02 - Build podcast discovery table](02-podcast-discovery-table.md)
