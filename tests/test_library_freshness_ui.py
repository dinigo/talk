"""Recent-content badges retain the shared 24-hour freshness policy."""
import subprocess
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize("filename", ["audiobooks/discovery.js", "podcasts/discovery.js"])
def test_recent_badge_is_inside_title_text_not_a_separate_column(filename):
    component = (PROJECT_ROOT / "web" / filename).read_text()
    title_class = "audiobook-title" if filename.startswith("audiobook") else "podcast-title"
    title_text = component.split(f'<button class="{title_class}"', 1)[1].split("</button>", 1)[0]
    assert '<p-badge' in title_text
    assert 'v-if="isFresh(data.created_at)"' in title_text
    badge = title_text.split('<p-badge', 1)[1].split('</p-badge>', 1)[0]
    assert 'severity="success"' in badge
    assert 'value=' not in badge
    assert 'class="freshness-badge"' in title_text
    assert 'aria-label="Added within 24 hours"' in title_text
    assert title_text.index('<p-badge') < title_text.index("{{ data.title }}")
    assert "freshness-dot" not in component


def test_freshness_policy_excludes_exactly_24_hours_future_and_invalid_dates():
    result = subprocess.run(
        ["node", "--input-type=module", "-e", """
            import assert from 'node:assert/strict';
            import {isFresh} from './web/podcasts/discovery-utils.mjs';
            const now = new Date('2026-10-14T12:00:00Z');
            assert.equal(isFresh(now.toISOString(), now), true);
            assert.equal(isFresh('2026-10-13T12:00:00.001Z', now), true);
            assert.equal(isFresh('2026-10-13T12:00:00Z', now), false);
            assert.equal(isFresh('2026-10-13T11:59:59Z', now), false);
            assert.equal(isFresh('2026-10-14T12:00:00.001Z', now), false);
            assert.equal(isFresh('invalid', now), false);
        """],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
