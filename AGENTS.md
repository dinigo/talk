# Project conventions

## Development workflow

Record reusable project-wide conventions in this file and durable implementation
context in Git history.

Make surgical changes. Prefer deleting unnecessary code over adding or relocating
it. Simple is better than complex; complex is better than complicated.

## Audiobook metadata

Book titles use the first alphabetically ordered audio file's `album` tag;
chapter labels use each file's `title` tag. Keep filename order for chapter
display and playback, even when track tags or titles imply a different order.
Preserve folder names and file paths as identities when changing display titles.

## Voice selection

Web conversions preserve selected voices in selection order through API requests
and queued jobs. Multiple voices cycle by chapter position (including skipped
chapters); non-book text uses the first. Empty lists retain automatic selection,
and legacy scalar `voice` requests remain supported.

Keep TTS model selection operator-side. Send reference voices to the configured
provider; keep MLX and the standalone OpenCode plugin out of Talk's runtime.

## Dashboard UI

Tabs own panel visibility; keep the player outside Tabs so navigation preserves
playback. Put theme token overrides in `web/shell/theme.js` and layout rules in the
`app` CSS layer after `primevue`. Freshness badges and navigation counts share
the 24-hour `isFresh` policy, separate from listening status. Animate breadcrumb
labels only when they overflow, and respect reduced-motion preferences.
Anchor floating actions to the content area, whose bounds exclude the player,
and reserve scroll padding so the final rows remain reachable.
Tab counts share fully rounded badges regardless of digit count; row freshness
uses a valueless green Badge with an accessible label. Audiobook expansion is
single-open, with a trailing chevron. On mobile (<=640px) books render as
cards (cover left, details right) with a split Play button showing the resume
chapter plus chapter and book progress; overflow actions live in its dropdown.
The player bar shows the playing book's cover thumbnail. The Add content dialog
is its own component (`web/shell/add-content-dialog.js`).
Player selection uses `readify.playerState`, separate from fingerprint listening
history and the migration-only `readify.player` key. Restore without autoplay.
Feed dashboard polls into `player.updateLibrary`; chapter-end playback must use
prepared metadata synchronously because background HTTP can stall.

## Frontend layout

Browser-native ES modules live in `web/{api,shell,player,podcasts,audiobooks}`;
keep explicit relative imports with extensions and avoid adding a build step.
Only runtime files belong in the publicly served `web/` tree. Frontend unit
tests mirror features under `tests/frontend/unit`; real-browser regressions live
under `tests/frontend/browser` and run separately via `task test:frontend:browser`.
