# talk

Text-to-speech and audiobook generation platform.

## Local setup

Run `cp config.example.yaml config.yaml` before starting Talk or running the
Python tests. Edit `config.yaml` to add your own reference voices, clips, and RSS
feeds. `TTS_CONFIG_FILE` can point to an alternative local configuration file.
Keep real configuration, audio, and credentials outside the published repository.

Talk's web app does not provide user authentication. If you deploy it, limit
access to a trusted network or put it behind an authenticated reverse proxy.
The optional `task audiobookshelf` helper requires the `ABS_PASS` environment
variable and binds Audiobookshelf to loopback.

## Docker

GitHub Actions publishes `ghcr.io/dinigo/talk:latest` for amd64 (Intel and AMD)
and arm64 (including Apple silicon) on
pushes to `main`, with a `sha-<commit>` tag for each build. Set the package
visibility to public in GitHub to allow anonymous pulls. Use the published image
in place of `talk` below, or build locally:

```sh
docker build -t talk .
docker run --rm -p 127.0.0.1:8000:8000 \
  -v talk-output:/app/output -v talk-downloads:/app/downloads \
  -v talk-uploads:/app/uploads talk
```

Open <http://localhost:8000>. The image starts with the empty example configuration.
For synthesis, pass `TTS_API_BASE_URL` pointing to your oMLX server. Mount your
configuration and voice recordings read-only, and set `TTS_CONFIG_FILE` to the
mounted YAML path. If authentication is required, mount the key file separately
and set `TTS_API_KEY_FILE` to its path inside the container.

If your network uses a custom certificate authority, pass a CA bundle at build
time with `docker build --secret id=build_ca,src=/path/to/ca-bundle.pem -t talk .`.
The bundle is used for dependency downloads and is not stored in the image.

## Speech provider

Talk sends synthesis to an oMLX server; it does not load models locally. Set
these on the machine or container running Talk:

```dotenv
TTS_API_BASE_URL=http://127.0.0.1:8002/v1
TTS_API_KEY_FILE=~/.secrets/api-key
TTS_MODEL=Qwen3-TTS
```

`TTS_MODEL` is an administrator setting, not a dashboard choice. Use an oMLX
model that supports voice cloning. Talk sends the selected voice's WAV and
transcript with each synthesis request. Keep the key outside the application
configuration file and use a private HTTPS address or tunnel when the provider
runs on another machine. In a container, loopback points to the container itself;
use the reachable provider address and mount the key and voice samples. Install
`ffmpeg` to export MP3s; CLI playback additionally needs PortAudio and an audio
output device.

If the provider is unavailable, Talk reports conversion failures without
retrying locally. The library and completed audio remain playable.

## Book conversions

EPUB conversions use the table of contents for chapter boundaries and titles,
keeping nested subsections inside their parent chapter and preserving reading
order. Heading detection is a fallback when no usable table of contents exists.
Chapter openings remain part of the narration.

With chapter intros enabled, the musical intro announces only the chapter title;
the narration does not repeat that heading. Without an intro, the heading stays
in the narration.

Running conversions can be canceled from the jobs panel. Cancellation stops
before starting the next synthesis request or chapter. Completed chapters and
cached chunks remain available; an unfinished chapter is not published as a
complete MP3.
Cancellation does not remove library audio. When rebuilding a book whose old
chapter structure was incorrect, remove its old library entry before resubmitting
to avoid retaining obsolete tracks.

## Web player

Playback stays active when switching library tabs. Returning listeners see their
last selected podcast or audiobook chapter and saved position; reload restores
the player paused rather than starting audio automatically. Player state and
listening history are stored in the current browser, not shared across devices.
New users see the player after selecting something to play.
Saved selections, including legacy player state, restore without waiting for
configuration or dashboard requests. If selection is missing or invalid, the
library recovers a player from listening history without waiting for configuration.
New progress records include listening timestamps to select the most recently
used item. Older history has no timestamps, so recovery uses its last matching
entry; exact listening order cannot be recovered for those records.
The player bar retains its compact two-row layout: cover/title and Auto play
next above the browser's audio controls, without an extra transport/settings row.
Chapter progress shows the current playback position independently of the
listened/completed label, including short chapters and replays. Playback-measured
duration is used when available, even if library duration metadata is missing.

Automatic chapter continuation prepares the next item during playback instead
of waiting for a library request when the current chapter ends. Locked-device
playback still depends on browser and operating-system background media policies
and network availability; it is not offline playback.

System media controls use the current chapter's title, book/show, author and
cover. Supported browsers can play, pause, stop (keeping the saved position),
skip backward/forward, seek and move between queued chapters or siblings.
Previous restarts the current chapter after three seconds; pressing it near the
start moves to the previous chapter. Explicit queues retain their own order and
history across reloads, including when their final chapter is selected.
Unavailable next/previous actions are disabled instead of advertising a no-op.
Position and playback speed stay in sync with the
web player. Available controls depend on the browser and operating system.
Library refreshes update the active item's native title, author and cover without
reloading its audio or changing playback position. Metadata is also republished
after source changes, media metadata loading, playback and foreground return.
The web Media Session API cannot publish a browsable queue of sibling podcast
covers to iPhone's native player; its artwork describes only the current item.
Embedded MP4/M4B chapters and MP3 ID3 CHAP timestamps are exposed as experimental
`chapterInfo` on supporting browsers, with the file's cover. They also drive
next/previous actions. This describes chapters within one media timeline,
not a queue of separate files; Safari does not support native `chapterInfo`.

The player core retains saved speed (0.5x to 3x) and separate backward/forward intervals
(5 to 120 seconds) in the current browser. Defaults remain -15/+30 seconds;
native seek commands with an explicit `seekOffset` override these preferences.
The optional sleep timer can pause after 15/30/45/60 minutes or at the end of the current
chapter, before automatic continuation. For embedded chapters it stops at the
next timestamp; otherwise it stops at file end. Time limits use elapsed wall
time, including pauses. Timers can be canceled or replaced and do not restore
after reload. Browsers may suspend background timers; expiry is also checked on
playback events and when returning to the page, but exact locked-device timing
cannot be guaranteed.
These preferences and timer controls are not exposed as an expanded web toolbar.

Audiobooks always appear newest-added first on desktop and mobile, ignoring
previously saved column sorting.

Chapter display and playback use natural filename
order: numeric parts sort as numbers, so chapter 13 precedes 129, 130, and 131.
Book titles still use the first alphabetically ordered audio file's `album` tag.

## Frontend development

The frontend uses browser-native ES modules and CDN-loaded Vue/PrimeVue. Serve it
with `task serve`; no frontend build, bundler or package installation is needed.
Use explicit relative imports, including file extensions, between modules.

```text
web/
  index.html, app.js, app.css
  api/           Backend HTTP client
  shell/         Navigation, jobs, theme and Add content dialog
  player/        Playback, media session and breadcrumb
  podcasts/      Podcast discovery and listening history
  audiobooks/    Book discovery, cards and chapters
tests/
  frontend/
    unit/        Fast Node tests grouped by the same features
    browser/     Real-browser regressions
  test_*.py      Python and frontend integration tests
```

Run `task test:frontend` for unit tests and `task test:frontend:browser` for
browser regressions. The latter needs Google Chrome (override its path with
`CHROME_BIN`) and network access to the pinned CDN scripts. Tests live outside
`web/` so the static server does not expose them.

The OpenCode narration plugin is maintained separately and does not call Talk.
