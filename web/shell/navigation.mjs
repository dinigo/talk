import {isFresh} from '../podcasts/discovery-utils.mjs';

const VIEWS = ['podcasts', 'audiobooks', 'jobs'];

export function isNavigationView(view) {
    return VIEWS.includes(view);
}

export function viewFromHash(hash) {
    const view = hash.replace(/^#/, '');
    return isNavigationView(view) ? view : 'podcasts';
}

// Counts refer to the whole library, not a discovery table's current filters.
// Books count once per group; podcasts count individual episodes.
export function countFreshItems(section, now = new Date()) {
    const groups = section?.groups || [];
    const items = section?.name === 'audiobooks'
        ? groups : groups.flatMap(group => group.items || []);
    return items.filter(item => isFresh(item.created_at, now)).length;
}

export function appendNotification(notifications, text, {id, severity = 'info', duration = 5000}) {
    const urgent = severity === 'error' || severity === 'warn';
    return [...notifications.slice(-4), {
        id, text, severity,
        life: urgent ? null : duration,
        role: urgent ? 'alert' : 'status',
        live: urgent ? 'assertive' : 'polite',
    }];
}
