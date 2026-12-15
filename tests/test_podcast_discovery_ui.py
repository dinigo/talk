"""Public dashboard seam checks for the podcast discovery table."""

import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).parent.parent


def test_podcast_discovery_display_rules():
    result = subprocess.run(
        ["node", "--test", "tests/frontend/unit/podcasts/discovery-utils.test.mjs"],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_podcast_discovery_uses_compact_rows_and_keeps_metadata_warnings_visible():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    assert 'size="small" class="podcast-table"' in component
    assert "<p-column expander" not in component
    assert '<template #expansion' not in component
    assert "inline-metadata-warning" in component


def test_podcast_discovery_uses_titles_for_playback_and_marks_played_rows():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    assert '@click="actions.play(data, data.groupName)"' in component
    assert 'label="Play All"' in component
    assert ':row-class="rowClass"' in component
    assert 'header="Status"' not in component
    assert "label: 'Download'" in component
    assert "label: 'Copy link'" in component


def test_podcast_discovery_greys_out_and_hides_played_rows():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    styles = (PROJECT_ROOT / "web" / "app.css").read_text()

    # Each row's played state is computed from attachListeningHistory
    # (which delegates to isEpisodePlayed, honoring manual overrides) per fingerprint.
    assert "attachListeningHistory(episode, listeningHistory.value)" in component
    assert "function rowClass(item) {\n            return item.played ? 'played-episode' : '';\n        }" \
        in component

    # The hide-played filter excludes rows whose computed played state (including
    # manual overrides, folded into item.played by attachListeningHistory) is true.
    assert "if (hidePlayed.value && item.played) return false;" in component

    # Played rows get a distinct greyed-out style.
    assert (
        ".podcast-table .played-episode > td { "
        "color: var(--p-surface-400); }"
    ) in styles
    assert ".podcast-table .played-episode .podcast-meta-pill," in styles


def test_podcast_discovery_title_click_plays_and_overflow_menu_holds_actions():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    styles = (PROJECT_ROOT / "web" / "app.css").read_text()

    # Clicking the episode title starts playback of that row's episode.
    assert 'class="podcast-title" type="button"' in component
    assert '@click="actions.play(data, data.groupName)"' in component
    assert "text-decoration: underline;" in styles
    assert 'aria-label="More actions" @click="toggleMenu($event, data)"' in component
    assert '<p-menu :ref="element => menus[data.path] = element" popup' in component
    assert ':model="menuItems(data)"' in component
    assert '<p-column header-style="width: 3rem" body-class="podcast-actions-cell">' in component
    assert 'header="Actions"' not in component


def test_podcast_phone_rows_have_title_then_three_metadata_pills():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    styles = (PROJECT_ROOT / "web" / "app.css").read_text()

    assert '<div class="podcast-title-row">' in component
    assert '<div class="podcast-mobile-meta">' in component
    assert component.count('class="podcast-meta-pill"') == 3
    assert ".podcast-table .p-datatable-tbody > tr > td:first-child {" in styles
    assert "max-width: calc(100vw - 2rem);" in styles
    assert "text-overflow: ellipsis;" in styles
    assert "grid-template-columns: minmax(0, 1fr) auto auto;" in styles
    assert ".podcast-meta-pill + .podcast-meta-pill::before {" in styles
    assert 'content: "·";' in styles
    title_button = component.split('<button class="podcast-title"', 1)[1].split("</button>", 1)[0]
    assert 'class="freshness-badge"' in title_button
    assert title_button.index('<p-badge') < title_button.index("{{ data.title }}")
    assert "padding-left: 0.9rem;" not in styles
    assert "td.podcast-actions-cell {" in styles


def test_podcast_added_date_never_wraps_in_table():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()
    styles = (PROJECT_ROOT / "web" / "app.css").read_text()

    assert 'header-class="podcast-added" body-class="podcast-added"' in component
    assert ".podcast-table .podcast-added { white-space: nowrap; }" in styles


def test_podcast_play_all_uses_caret_right_icon():
    component = (PROJECT_ROOT / "web" / "podcasts" / "discovery.js").read_text()

    assert '<p-button label="Play All" icon="pi pi-caret-right"' in component
    assert "pi-play" not in component
