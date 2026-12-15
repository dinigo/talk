import assert from 'node:assert/strict';
import test from 'node:test';

import {
    attachListeningHistory, formatAddedAge, formatDuration, isEpisodePlayed, migrateLegacyPlayer,
    lastListenedSelection, recordListeningProgress, setManualPlayed, sortEpisodes, startPlaybackQueue,
} from '../../../../web/podcasts/discovery-utils.mjs';

test('formats episode durations for discovery rows', () => {
    assert.equal(formatDuration(3661.9), '1:01:01');
    assert.equal(formatDuration(null), '—');
});

test('recovers selection from legacy history and ranks new progress by listening time', () => {
    const first = {path: 'first.mp3', fingerprint_sha256: 'first'};
    const second = {path: 'second.mp3', fingerprint_sha256: 'second'};
    const library = {sections: [{groups: [{name: 'Folder', title: 'Book', items: [first, second]}]}]};
    const history = {
        first: {resume: 12, lastPlayedAt: 200},
        second: {resume: 37, lastPlayedAt: 100},
        deleted: {resume: 50, lastPlayedAt: 300},
    };
    assert.deepEqual(lastListenedSelection(library, history), {...first, groupName: 'Book', time: 12});
    assert.deepEqual(lastListenedSelection(library, {second: {resume: 37}}),
        {...second, groupName: 'Book', time: 37});
    assert.equal(lastListenedSelection(library, {first: {manualPlayed: true}}), null);
    const updated = recordListeningProgress(history, second, 38, 120);
    assert.ok(updated.second.lastPlayedAt >= 200);
    assert.deepEqual(lastListenedSelection(library, updated), {...second, groupName: 'Book', time: 38});
    assert.equal(recordListeningProgress(updated, second, 38, 120).second.lastPlayedAt,
        updated.second.lastPlayedAt, 'Saving unchanged position must not change recency');
});

test('formats recently added episodes with the specified age labels', () => {
    const now = new Date('2026-09-10T12:00:00+02:00');

    assert.equal(formatAddedAge('2026-09-10T11:30:00+02:00', now), 'New');
    assert.equal(formatAddedAge('2026-09-10T09:10:00+02:00', now), '2h');
    assert.equal(formatAddedAge('2026-09-07T11:59:00+02:00', now), '3d');
    assert.equal(formatAddedAge('2026-09-02T12:00:00+02:00', now), '2026-09-02');
});

test('identifies played episodes from measured progress or a manual override', () => {
    assert.equal(isEpisodePlayed({duration: 3600, furthest: 3420}), true);
    assert.equal(isEpisodePlayed({duration: 3600, furthest: 3300}), true);
    assert.equal(isEpisodePlayed({duration: 3600, furthest: 3299}), false);
    assert.equal(isEpisodePlayed({duration: 120, furthest: 0}), false);
    assert.equal(isEpisodePlayed({duration: 3600, furthest: 20, manualPlayed: true}), true);
    assert.equal(isEpisodePlayed({duration: 3600, furthest: 3600, manualPlayed: false}), false);
});

test('queues visible episodes in their selected sort order from the first unplayed one', () => {
    const episodes = [
        {title: 'Zulu', duration_seconds: 1800, furthest: 1800},
        {title: 'Alpha', duration_seconds: 1800, furthest: 0},
        {title: 'Bravo', duration_seconds: 1800, furthest: 0},
    ];
    const sorted = sortEpisodes(episodes, 'title', 1);

    assert.deepEqual(sorted.map(({title}) => title), ['Alpha', 'Bravo', 'Zulu']);
    assert.deepEqual(startPlaybackQueue(sorted).map(({title}) => title), ['Alpha', 'Bravo', 'Zulu']);
    assert.deepEqual(startPlaybackQueue([{...episodes[0]}]).map(({title}) => title), ['Zulu']);
});

test('starts the queue from the first row when every visible episode is already played', () => {
    const allPlayed = [
        {title: 'Alpha', duration_seconds: 1800, furthest: 1800},
        {title: 'Bravo', duration_seconds: 1800, furthest: 1800},
        {title: 'Zulu', duration_seconds: 1800, furthest: 1800, manualPlayed: true},
    ];

    assert.deepEqual(startPlaybackQueue(allPlayed).map(({title}) => title), ['Alpha', 'Bravo', 'Zulu']);
});

test('respects manual played overrides when picking the queue start and mid-list unplayed rows', () => {
    const mixed = [
        {title: 'Alpha', duration_seconds: 1800, furthest: 1800, manualPlayed: false},
        {title: 'Bravo', duration_seconds: 1800, furthest: 900},
        {title: 'Zulu', duration_seconds: 1800, furthest: 1800},
    ];

    assert.deepEqual(startPlaybackQueue(mixed).map(({title}) => title), ['Alpha', 'Bravo', 'Zulu']);
});

test('preserves fingerprinted progress and migrates a resolvable legacy player path', () => {
    const episode = {path: 'podcasts/renamed.mp3', fingerprint_sha256: 'same-audio', duration_seconds: 1200};
    const migrated = migrateLegacyPlayer({}, {path: episode.path, time: 600}, [episode]);
    const progressed = recordListeningProgress(migrated, episode, 300, 1200);
    const manuallyUnplayed = setManualPlayed(progressed, episode.fingerprint_sha256, false);

    assert.deepEqual(attachListeningHistory({...episode, path: 'podcasts/copied.mp3'}, manuallyUnplayed), {
        ...episode,
        path: 'podcasts/copied.mp3',
        resume: 300,
        furthest: 600,
        duration: 1200,
        manualPlayed: false,
        played: false,
    });
});

test('leaves history untouched when the legacy player path no longer resolves', () => {
    const episode = {path: 'podcasts/current.mp3', fingerprint_sha256: 'current-audio', duration_seconds: 1200};
    const history = {};

    assert.doesNotThrow(() => {
        const migrated = migrateLegacyPlayer(history, {path: 'podcasts/deleted.mp3', time: 600}, [episode]);
        assert.equal(migrated, history);
    });
    assert.doesNotThrow(() => migrateLegacyPlayer(history, null, [episode]));
});

test('migrating the legacy player twice does not override newer progress', () => {
    const episode = {path: 'podcasts/legacy.mp3', fingerprint_sha256: 'legacy-audio', duration_seconds: 1200};
    const legacyPlayer = {path: episode.path, time: 600};

    const firstMigration = migrateLegacyPlayer({}, legacyPlayer, [episode]);
    const progressed = recordListeningProgress(firstMigration, episode, 1100, 1200);
    const secondMigration = migrateLegacyPlayer(progressed, legacyPlayer, [episode]);

    assert.equal(secondMigration, progressed);
    assert.equal(secondMigration[episode.fingerprint_sha256].resume, 1100);
});

test('uses a resolved legacy resume position while keeping its fingerprinted identity', () => {
    const episode = {
        path: 'podcasts/legacy.mp3', fingerprint_sha256: 'legacy-audio', duration_seconds: 1200,
        resume: 300,
    };

    assert.equal(attachListeningHistory(episode, {
        'legacy-audio': {resume: 120, furthest: 120, duration: 1200},
    }).resume, 300);
});
