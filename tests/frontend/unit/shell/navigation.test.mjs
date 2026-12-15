import assert from 'node:assert/strict';
import test from 'node:test';
import {appendNotification, countFreshItems, isNavigationView, viewFromHash} from '../../../../web/shell/navigation.mjs';

test('hash navigation accepts the three attached views and defaults safely', () => {
    for (const view of ['podcasts', 'audiobooks', 'jobs']) {
        assert.equal(isNavigationView(view), true);
        assert.equal(viewFromHash(`#${view}`), view);
    }
    for (const hash of ['', '#add', '#missing', '#jobs/other']) {
        assert.equal(viewFromHash(hash), 'podcasts');
    }
    assert.equal(isNavigationView('add'), false); // Add is a dialog, not a fourth panel.
});

test('tab badges count recent episodes and whole books using the same 24-hour policy as rows', () => {
    const now = new Date('2026-10-14T12:00:00Z');
    const recent = {created_at: '2026-10-14T11:00:00Z'};
    const old = {created_at: '2026-10-13T12:00:00Z'};
    const invalid = {created_at: 'invalid'};
    const future = {created_at: '2026-10-15T12:00:00Z'};
    assert.equal(countFreshItems({name: 'podcasts', groups: [
        {items: [recent, recent, old]}, {items: [invalid, future, recent]},
    ]}, now), 3);
    assert.equal(countFreshItems({name: 'audiobooks', groups: [
        {...recent, items: [old, old]}, {...old, items: [recent]}, invalid, future,
    ]}, now), 1);
    assert.equal(countFreshItems(undefined, now), 0);
    assert.equal(countFreshItems({name: 'podcasts', groups: [{}]}, now), 0);
    assert.equal(countFreshItems({name: 'podcasts', groups: [{items: [recent]}]},
        new Date('2026-10-15T12:00:00Z')), 0);
});

test('Message notifications are bounded, immutable and announce ordinary updates politely', () => {
    const original = [];
    let messages = original;
    for (let id = 1; id <= 7; id++) {
        messages = appendNotification(messages, `Update ${id}`, {id, severity: 'success', duration: 7000});
    }
    assert.deepEqual(original, []);
    assert.deepEqual(messages.map(message => message.id), [3, 4, 5, 6, 7]);
    assert.deepEqual(messages[0], {
        id: 3, text: 'Update 3', severity: 'success', life: 7000, role: 'status', live: 'polite',
    });
});

test('errors and warnings remain dismissible rather than disappearing before they can be read', () => {
    for (const severity of ['error', 'warn']) {
        const [message] = appendNotification([], '<long error path>', {id: 1, severity});
        assert.equal(message.life, null);
        assert.equal(message.role, 'alert');
        assert.equal(message.live, 'assertive');
        assert.equal(message.text, '<long error path>'); // Rendered as text, never HTML.
    }
    assert.equal(appendNotification([], 'Info', {id: 1})[0].life, 5000);
});
