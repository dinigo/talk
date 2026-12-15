"""Public dashboard seam checks for the audiobook discovery table."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).parent.parent


def test_audiobook_discovery_persists_filters_and_page_size_with_fixed_added_order():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    # Preferences are loaded from a dedicated localStorage key on setup...
    assert "const PREFERENCES_KEY = 'readify.audiobook-discovery';" in component
    assert "const saved = loadPreferences();" in component

    # Filters and page size restore without reviving old sorting preferences.
    for seeded_ref in (
        "const search = ref(saved.search || '');",
        "const authors = ref(saved.authors || []);",
        "const hideCompleted = ref(Boolean(saved.hideCompleted));",
        "const rows = ref(saved.rows || 25);",
    ):
        assert seeded_ref in component
    assert "const savedStatus = saved.status === 'played' ? 'completed'" in component
    assert "const status = ref(['new', 'started', 'completed'].includes(savedStatus)" in component

    # Changes to any of those refs are persisted back to the same localStorage key.
    assert (
        "watch([search, authors, status, hideCompleted, rows], () => {"
        in component
    )
    assert "localStorage.setItem(PREFERENCES_KEY, JSON.stringify({" in component
    for persisted_field in (
        "search: search.value,",
        "authors: authors.value,",
        "status: status.value,",
        "hideCompleted: hideCompleted.value,",
        "rows: rows.value,",
    ):
        assert persisted_field in component

    assert 'v-model:rows="rows"' in component
    assert ':rows-per-page-options="[25, 50, 100]"' in component
    assert "sortAudiobooks(filteredBooks.value)" in component
    assert 'v-model:sort-field' not in component
    assert 'v-model:sort-order' not in component
    assert 'saved.sortField' not in component
    assert 'saved.sortOrder' not in component
    assert 'sortable' not in component


def test_audiobook_discovery_supports_search_author_played_state_and_pagination():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    # A free-text search input filters books (by title, author, tags, and chapter titles).
    assert 'v-model="search"' in component
    assert 'aria-label="Search books"' in component

    # An author multi-select narrows the visible books to the chosen authors.
    assert '<p-multiselect v-model="authors"' in component

    # A status select distinguishes untouched, started, and completed books.
    assert "{label: 'All statuses', value: 'all'}" in component
    assert "{label: 'New', value: 'new'}" in component
    assert "{label: 'Started', value: 'started'}" in component
    assert "{label: 'Completed', value: 'completed'}" in component
    assert '<p-select v-model="status" :options="statusOptions"' in component

    # A separate "hide completed" switch is available alongside the played-state select.
    assert '<p-toggleswitch v-model="hideCompleted"></p-toggleswitch>' in component

    # The datatable paginates with the required 25/50/100 page-size choices.
    assert "paginator" in component
    assert ':rows-per-page-options="[25, 50, 100]"' in component

    # All active filters (search/authors/status/hideCompleted) feed into the same
    # filterAudiobooks utility that drives the rendered rows.
    assert "filterAudiobooks(books.value, {" in component
    assert "search: search.value," in component
    assert "authors: authors.value," in component
    assert "status: status.value," in component
    assert "hideCompleted: hideCompleted.value," in component


def test_audiobook_discovery_expands_to_cover_and_filename_ordered_chapter_list():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    # The datatable supports row expansion, keyed by book path, toggled by
    # clicking the book title.
    assert "v-model:expanded-rows=\"expandedRows\"" in component
    assert "<p-column expander" not in component
    assert '@click="toggleExpansion(data)"' in component

    # Expanded rows retain the simple ordered chapter playback list beside the cover.
    assert '<template #expansion="{data}">' in component
    expansion = component.split('<template #expansion="{data}">')[1]
    assert 'v-for="tag in data.tags"' not in expansion
    assert '<audiobook-chapters :chapters="data.chapters"' in expansion
    chapters = (PROJECT_ROOT / "web" / "audiobooks" / "chapters.js").read_text()
    assert '@row-click="$emit(\'play\', $event.data)"' in chapters
    assert '{{ data.displayTitle }}' in chapters
    assert '{{ formatDuration(data.duration_seconds) }}' in chapters
    assert '@play="chapter => playChapter(data, chapter)"' in expansion


def test_audiobook_discovery_uses_mobile_cards_and_shared_chapters_with_metadata_fallback():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()
    utils = (PROJECT_ROOT / "web" / "audiobooks" / "discovery-utils.mjs").read_text()

    assert '<p-datatable v-if="isMobile" :value="visibleBooks"' in component
    assert '<audiobook-card :book="data"' in component

    # Missing/unavailable metadata degrades gracefully instead of throwing or
    # rendering blank/undefined: unknown author falls back to a label, unknown
    # duration renders as an em dash, and an empty chapter list shows a
    # dedicated warning instead of an empty table.
    assert "const author = firstChapter.metadata?.normalized?.artist || 'Unknown author';" in utils
    assert "if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—';" in (
        PROJECT_ROOT / "web" / "podcasts" / "discovery-utils.mjs"
    ).read_text()
    chapters = (PROJECT_ROOT / "web" / "audiobooks" / "chapters.js").read_text()
    assert 'v-else class="metadata-warning"' in chapters
    assert "No playable chapter metadata is available." in chapters


def test_audiobook_title_has_inline_accessible_chevron_without_expander_column():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    assert "<p-column expander" not in component
    assert ':aria-expanded="Boolean(expandedRows[data.path])"' in component
    title = component.split('<button class="audiobook-title"', 1)[1].split("</button>", 1)[0]
    assert '{{ data.title }}</span>' in title
    assert title.index('</span>') < title.index('class="audiobook-chevron"')
    assert "expandedRows[data.path] ? 'pi-chevron-down' : 'pi-chevron-right'" in title
    assert 'class="audiobook-chevron" aria-hidden="true"' in title
    css = (PROJECT_ROOT / "web" / "app.css").read_text()
    assert '.audiobook-title {\n    display: flex;\n    width: 100%;' in css
    assert '.audiobook-chevron { flex-shrink: 0; margin-inline-start: auto;' in css


def test_audiobook_cover_is_lazy_and_only_shown_on_expansion_with_error_fallback():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()
    before_expansion, expansion = component.split('<template #expansion="{data}">', 1)

    assert "<img" not in before_expansion
    assert 'v-if="data.cover_url && !failedCovers[data.cover_url]"' in expansion
    assert ':src="data.cover_url"' in expansion
    assert ':alt="\'Cover of \' + data.title"' in expansion
    assert 'loading="lazy"' in expansion
    assert '@error="failedCovers[data.cover_url] = true"' in expansion
    assert '<audiobook-chapters :chapters="data.chapters"' in expansion


def test_audiobook_discovery_shows_status_title_author_added_chapters_duration_and_actions():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    # One column per required field, each bound to the underlying book data.
    assert 'p-column field="status" header="Status"' in component
    assert "{new: 'New', started: 'Started', completed: 'Completed'}[data.status]" in component
    assert 'p-column field="title" header="Title"' in component
    assert 'p-column field="author" header="Author"' in component
    assert 'p-column field="created_at" header="Added"' in component
    assert 'p-column field="chapter_count" header="Chapters"' in component
    assert 'p-column field="duration_seconds" header="Duration"' in component

    # An actions column exposes play-all plus an overflow menu for the row.
    assert '<p-column header-style="width: 6rem">' in component
    assert 'header="Actions"' not in component
    assert 'aria-label="Play all chapters" @click="playAll(data)"' in component
    assert 'aria-label="More actions" @click="toggleMenu($event, data)"' in component


def test_played_chapters_use_lighter_grey():
    styles = (PROJECT_ROOT / "web" / "app.css").read_text()

    assert (
        ".audiobook-details .played-chapter, .audiobook-card .played-chapter { "
        "color: var(--p-surface-400); }"
    ) in styles


def test_audiobook_status_uses_chips_with_distinct_labels_icons_and_classes():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()
    chip = component.split("<p-chip", 1)[1].split("</p-chip>", 1)[0]

    assert ':label="{new: \'New\', started: \'Started\', completed: \'Completed\'}[data.status]"' in chip
    assert ':icon="{new: \'pi pi-sparkles\', started: \'pi pi-headphones\', completed: \'pi pi-check-circle\'}[data.status]"' in chip
    assert 'class="audiobook-status"' in chip
    assert ':class="\'audiobook-status-\' + data.status"' in chip
    assert "severity" not in chip
    assert "<p-tag" not in component


def test_audiobook_play_all_uses_caret_right_and_preserves_primevue_icon_class():
    component = (PROJECT_ROOT / "web" / "audiobooks" / "discovery.js").read_text()

    assert ":class=\"['pi pi-caret-right', slotProps.class]\"" in component
    assert "pi-play" not in component
