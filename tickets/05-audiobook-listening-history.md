# Track audiobook completion and chapter queues

**Type:** AFK

## What to build

Apply fingerprint-keyed browser history to audiobook chapters, aggregate book
completion, and provide chapter-aware playback queues while keeping measured
progress and book-level manual overrides independent.

## Acceptance criteria

- [ ] Resume chapters from their latest position and track furthest position separately.
- [ ] Grey chapters at 95% completion or five minutes remaining.
- [ ] Complete books from aggregate chapter progress or a separate book-level override.
- [ ] Do not alter chapter progress when manually completing a book.
- [ ] Grey, filter, and hide completed books.
- [ ] Play All follows track order and starts at the first unfinished chapter,
      or the first chapter when all are complete.
- [ ] Manual chapter playback queues that chapter and its natural continuation.

## Blocked by

- [03 - Track podcast listening history and queues](03-podcast-listening-history.md)
- [04 - Build expandable audiobook table](04-audiobook-discovery-table.md)
