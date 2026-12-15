"""Public component wiring checks for the non-navigation playback breadcrumb."""

import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).parent.parent


def test_player_breadcrumb_uses_primevue_with_non_link_labels():
    component = (PROJECT_ROOT / "web" / "player" / "breadcrumb.js").read_text()

    assert "export const PlayerBreadcrumb" in component
    assert "current: {type: Object, default: null}" in component
    assert "buildPlayerBreadcrumbModel(props.current)" in component
    assert '<p-breadcrumb class="player-breadcrumb" :model="model"' in component
    assert 'role="group" aria-label="Currently playing"' in component
    assert '<template #item="{item}">' in component
    assert '<overflow-label :label="item.label">' in component
    assert "href=" not in component
    assert "command:" not in component
    assert "<a " not in component


def test_player_breadcrumb_measures_overflow_and_cleans_up_observers():
    component = (PROJECT_ROOT / "web" / "player" / "breadcrumb.js").read_text()

    assert 'class="breadcrumb-item-label"' in component
    assert 'class="breadcrumb-label-text"' in component
    assert "'is-overflowing': overflowing" in component
    assert ':tabindex="overflowing ? 0 : null"' in component
    assert "'--marquee-distance': `${-distance.value}px`" in component
    assert "new ResizeObserver(measure)" in component
    assert "observer.observe(viewport.value)" in component
    assert "observer.observe(text.value)" in component
    assert "watch(() => props.label" in component
    assert "await nextTick()" in component
    assert "onBeforeUnmount" in component
    assert "observer?.disconnect()" in component


def test_player_restore_and_auto_next_prefer_group_metadata_titles():
    result = subprocess.run(
        [
            "node", "--test", "--test-name-pattern",
            "restore and auto-next use metadata group titles",
            "tests/frontend/unit/player/breadcrumb-utils.test.mjs",
        ],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
