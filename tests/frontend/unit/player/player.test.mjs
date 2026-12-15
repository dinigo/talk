import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {buildMediaMetadata, chapterNavigation, positionState} from '../../../../web/player/media-session.mjs';
import {attachListeningHistory, recordListeningProgress} from '../../../../web/podcasts/discovery-utils.mjs';

const source = await readFile(new URL('../../../../web/player/player.js', import.meta.url), 'utf8');
const first = {path: 'book/01.mp3', title: 'First', fingerprint_sha256: 'one', duration_seconds: 120};
const second = {path: 'book/02.mp3', title: 'Second', fingerprint_sha256: 'two', duration_seconds: 180};
const third = {path: 'book/03.mp3', title: 'Third', fingerprint_sha256: 'three', duration_seconds: 240};
const libraryOf = (...items) => ({sections: [{groups: [{name: 'folder', title: 'Book', items}]}]});
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };

function setup({stored = {}, fetchDashboard = async () => ({library: libraryOf(first, second, third)}),
    resolveHistory = item => item, unavailableStorage = false, sessionOverrides = {},
    mediaSessionSupported = true, onProgress = () => {}} = {}) {
    const storage = new Map(Object.entries(stored));
    const events = new Map();
    const pageEvents = new Map();
    const actions = {};
    const warnings = [];
    const errors = [];
    const progress = [];
    const positions = [];
    const timeouts = new Map();
    let timeoutId = 0;
    let fetches = 0;
    let plays = 0;
    let now = 10000;
    let unmount;
    const element = {
        currentTime: 0, duration: 120, playbackRate: 1, paused: true, readyState: 0,
        addEventListener(event, callback, options) {
            const handlers = events.get(event) || [];
            handlers.push({callback, once: options?.once});
            events.set(event, handlers);
        },
        removeEventListener(event, callback) {
            events.set(event, (events.get(event) || []).filter(handler => handler.callback !== callback));
        },
        emit(event) {
            for (const handler of [...(events.get(event) || [])]) {
                if (handler.once) this.removeEventListener(event, handler.callback);
                handler.callback();
            }
        },
        play() { plays++; this.paused = false; return Promise.resolve(); },
        pause() { this.paused = true; },
    };
    const context = vm.createContext({
        Vue: {
            ref(value) {
                const callbacks = [];
                return {get value() { return value; }, set value(next) {
                    if (value === next) return;
                    const previous = value;
                    value = next; callbacks.forEach(callback => callback(next, previous));
                }, callbacks};
            },
            watch: (reference, callback) => reference.callbacks.push(callback),
            onBeforeUnmount: callback => { unmount = callback; },
        },
        localStorage: {
            getItem(key) { if (unavailableStorage) throw Error('blocked'); return storage.get(key) ?? null; },
            setItem(key, value) { if (unavailableStorage) throw Error('blocked'); storage.set(key, value); },
        },
        window: {
            addEventListener: (event, callback) => pageEvents.set(event, callback),
            removeEventListener: event => pageEvents.delete(event),
        },
        document: {
            visibilityState: 'visible',
            addEventListener: (event, callback) => pageEvents.set(event, callback),
            removeEventListener: event => pageEvents.delete(event),
        },
        navigator: {mediaSession: mediaSessionSupported ? {
            setActionHandler: (action, handler) => { actions[action] = handler; },
            setPositionState: value => positions.push(value),
            ...sessionOverrides,
        } : null},
        MediaMetadata: class { constructor(value) { Object.assign(this, value); } },
        Date: class extends Date { static now() { return now; } },
        setTimeout(callback, delay) {
            const id = ++timeoutId;
            timeouts.set(id, {callback, due: now + delay});
            return id;
        },
        clearTimeout: id => timeouts.delete(id),
        console: {warn: (...args) => warnings.push(args), error: (...args) => errors.push(args)},
        fetchDashboard: () => { fetches++; return fetchDashboard(); },
        libraryDownloadUrl: path => `/download/${path}`,
        buildMediaMetadata, chapterNavigation, positionState,
    });
    vm.runInContext(source.replace(/^import .*;\n/gm, '')
        .replace('export function usePlayer', 'globalThis.usePlayer = function'), context);
    const player = context.usePlayer({value: element}, (...args) => {
        progress.push(args);
        onProgress(...args);
    }, resolveHistory);
    return {player, element, storage, pageEvents, actions, warnings, errors, progress, positions,
        mediaSession: context.navigator.mediaSession,
        unmount: () => unmount(),
        timeouts,
        get plays() { return plays; }, get fetches() { return fetches; },
        tick() { now += 1001; player.onTimeUpdate(); },
        elapse(milliseconds, {runTimers = true} = {}) {
            now += milliseconds;
            if (!runTimers) return;
            for (const [id, timer] of [...timeouts]) {
                if (timer.due > now) continue;
                timeouts.delete(id);
                timer.callback();
            }
        },
        saved() { return JSON.parse(storage.get('readify.playerState') || 'null'); }};
}

test('fingerprinted selection survives immediate reload, restores paused and uses newer history', () => {
    const initial = setup();
    initial.player.play(first, 'Book');
    const reloaded = setup({stored: Object.fromEntries(initial.storage),
        resolveHistory: item => ({...item, resume: 37})});
    reloaded.player.restore(libraryOf(first, second));
    assert.equal(reloaded.player.current.value?.path, first.path);
    reloaded.element.emit('loadedmetadata');
    assert.equal(reloaded.element.currentTime, 37);
    assert.equal(reloaded.plays, 0);
});

test('restores without a dashboard and reconciles fingerprint history when the library arrives', () => {
    const harness = setup({
        stored: {'readify.playerState': JSON.stringify({version: 1, path: first.path, time: 37})},
        resolveHistory: item => attachListeningHistory(
            {...item, resume: undefined}, {one: {resume: 53}},
        ),
    });
    harness.player.restore();
    assert.equal(harness.player.current.value.path, first.path);
    harness.element.emit('loadedmetadata');
    harness.player.restore(libraryOf(first));
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 53);
    assert.equal(harness.player.current.value.fingerprint_sha256, 'one');
    assert.equal(harness.plays, 0);
});

test('recovers a missing selection from history without starting playback', () => {
    const harness = setup();
    harness.player.restore(libraryOf(first), {...first, time: 25, groupName: 'Book'});
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 25);
    assert.equal(harness.saved().path, first.path);
    assert.equal(harness.plays, 0);
});

test('restores the legacy last selection before config or dashboard is available', () => {
    const harness = setup({
        stored: {'readify.player': JSON.stringify({...first, time: 37, groupName: 'Book'})},
        fetchDashboard: () => new Promise(() => {}),
    });
    harness.player.restore();
    assert.equal(harness.player.current.value?.path, first.path);
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 37);
    assert.equal(harness.saved().time, 37);
    assert.equal(harness.plays, 0);
});

test('invalid saved selection falls back to the last listened chapter', () => {
    const harness = setup({stored: {'readify.playerState': '{"version":99,"path":"obsolete"}'}});
    harness.player.restore(libraryOf(first), {...first, time: 42, groupName: 'Book'});
    assert.equal(harness.player.current.value?.path, first.path);
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 42);
    assert.equal(harness.plays, 0);
    assert.ok(harness.warnings.some(([message]) => message === 'Could not restore invalid player state'));
});

test('library arrival fills native title, author and cover without reloading active playback', () => {
    const harness = setup({
        stored: {'readify.playerState': JSON.stringify({version: 1, path: first.path, time: 37})},
        fetchDashboard: () => new Promise(() => {}),
    });
    harness.player.restore();
    harness.element.emit('loadedmetadata');
    harness.actions.play();
    harness.element.currentTime = 42;
    const source = harness.element.src;
    const plays = harness.plays;
    const enriched = {...first, position: 1, cover_path: 'book/cover.jpg',
        metadata: {normalized: {artist: 'Author'}}};
    harness.player.updateLibrary(libraryOf(enriched, second));
    assert.equal(harness.mediaSession.metadata.title, '1. First');
    assert.equal(harness.mediaSession.metadata.artist, 'Author');
    assert.equal(harness.mediaSession.metadata.album, 'Book');
    assert.equal(harness.mediaSession.metadata.artwork[0].src, '/library/cover?path=book%2Fcover.jpg');
    assert.equal(harness.element.src, source);
    assert.equal(harness.element.currentTime, 42);
    assert.equal(harness.element.paused, false);
    assert.equal(harness.plays, plays);
    assert.equal(harness.saved().title, 'First');
    assert.equal(harness.saved().time, 42);
    assert.equal(harness.saved().cover_path, 'book/cover.jpg');
    assert.equal(harness.saved().metadata.normalized.artist, 'Author');
});

test('library enrichment keeps pending resume and supplies fresh metadata to queued chapters', () => {
    const harness = setup({fetchDashboard: () => new Promise(() => {})});
    harness.player.playQueue([{...first, resume: 37}, {...second, resume: 25}]);
    const enriched = item => ({...item, cover_path: 'book/cover.jpg',
        metadata: {normalized: {artist: 'Author'}}});
    harness.player.updateLibrary(libraryOf(enriched(first), enriched(second)));
    assert.equal(harness.saved().time, 37);
    assert.equal(harness.saved().queue.length, 1);
    assert.equal(harness.plays, 1);
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 37);
    harness.player.next();
    assert.equal(harness.mediaSession.metadata.title, 'Second');
    assert.equal(harness.mediaSession.metadata.artist, 'Author');
    assert.equal(harness.mediaSession.metadata.artwork[0].src, '/library/cover?path=book%2Fcover.jpg');
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 25);
});

test('metadata enrichment and paused reconciliation never overwrite authoritative listening history', () => {
    for (const [resume, metadataFirst] of [[0, true], [0, false], [53, true], [53, false]]) {
        let history = {one: {resume}};
        const harness = setup({
            stored: {'readify.playerState': JSON.stringify({version: 1, path: first.path, time: 37})},
            fetchDashboard: () => new Promise(() => {}),
            onProgress: (item, time, duration) => {
                history = recordListeningProgress(history, item, time, duration);
            },
            resolveHistory: (item, fallbackResume) => attachListeningHistory({
                ...item,
                ...(fallbackResume !== undefined
                    ? {resume: history[item.fingerprint_sha256]?.resume ?? fallbackResume} : {}),
            }, history),
        });
        harness.player.restore();
        if (metadataFirst) harness.element.emit('loadedmetadata');
        harness.player.updateLibrary(libraryOf(first));
        if (!metadataFirst) harness.element.emit('loadedmetadata');
        assert.equal(history.one.resume, resume);
        harness.player.restore(libraryOf(first));
        harness.element.emit('loadedmetadata');
        assert.equal(harness.element.currentTime, resume);
        assert.equal(history.one.resume, resume);
    }
});

test('changing a skip interval does not undo a pending native speed change', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.playbackRate = 1.5;
    harness.player.seekForward.value = 60;
    assert.equal(harness.element.playbackRate, 1.5);
    harness.player.onRateChange();
    assert.equal(harness.player.playbackRate.value, 1.5);
});

test('native metadata survives source replacement and is republished on media lifecycle events', () => {
    const harness = setup();
    const item = {...first, cover_path: 'book/cover.jpg',
        metadata: {normalized: {artist: 'Author'}}};
    Object.defineProperty(harness.element, 'src', {
        set() { harness.mediaSession.metadata = null; },
    });
    harness.player.play(item, 'Book');
    assert.equal(harness.mediaSession.metadata?.title, 'First');
    harness.mediaSession.metadata = null;
    harness.element.emit('loadedmetadata');
    assert.equal(harness.mediaSession.metadata?.artist, 'Author');
    harness.mediaSession.metadata = null;
    harness.player.onPlay();
    assert.equal(harness.mediaSession.metadata?.artwork[0].src, '/library/cover?path=book%2Fcover.jpg');
    harness.mediaSession.metadata = null;
    harness.pageEvents.get('visibilitychange')();
    assert.equal(harness.mediaSession.metadata?.title, 'First');
});

test('restoration and continuation use display group titles while retaining path identity', async () => {
    for (const title of ['Metadata book title', '']) {
        const library = libraryOf(first, second);
        library.sections[0].groups[0].title = title;
        const harness = setup({
            stored: {'readify.player': JSON.stringify({path: first.path, time: 42})},
            fetchDashboard: async () => ({library}),
        });
        harness.player.restore(library);
        harness.element.emit('loadedmetadata');
        assert.equal(harness.player.current.value.groupName, title || 'folder');
        assert.equal(harness.element.currentTime, 42);
        assert.equal(harness.plays, 0);
        await harness.player.onEnded();
        assert.equal(harness.player.current.value.groupName, title || 'folder');
        assert.equal(harness.player.current.value.path, second.path);
        assert.equal(harness.saved().path, second.path);
        assert.equal(harness.plays, 1);
    }
});

test('ended starts precomputed sibling synchronously while dashboard requests are suspended', async () => {
    let suspended = false;
    const harness = setup({fetchDashboard: () => suspended
        ? new Promise(() => {}) : Promise.resolve({library: libraryOf(first, second)})});
    harness.player.play(first, 'Book');
    await flush();
    suspended = true;
    harness.player.onEnded();
    assert.equal(harness.player.current.value.path, second.path);
    assert.equal(harness.plays, 2);
});

test('brand-new users have no player and corrupt or unavailable storage never throws', () => {
    const fresh = setup();
    fresh.player.restore(libraryOf(first));
    assert.equal(fresh.player.current.value, null);
    for (const state of ['{broken', 'null', '[]', '{"path":5}', '{"path":"x","version":99}']) {
        const harness = setup({stored: {'readify.playerState': state}});
        assert.doesNotThrow(() => harness.player.restore(libraryOf(first)));
        assert.equal(harness.player.current.value, null);
    }
    const blocked = setup({unavailableStorage: true});
    assert.doesNotThrow(() => blocked.player.restore(libraryOf(first)));
    assert.doesNotThrow(() => blocked.player.play(first, 'Book'));
    assert.ok(blocked.warnings.length > 0);
});

test('selection is distinct from legacy migration and restores legacy and non-fingerprinted media', () => {
    const item = {path: 'text.mp3', name: 'Article', duration_seconds: 300};
    const legacy = {path: item.path, time: 54, groupName: 'Articles'};
    const harness = setup({stored: {'readify.player': JSON.stringify(legacy)}});
    harness.player.restore(libraryOf(item));
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 54);
    assert.equal(harness.plays, 0);
    assert.equal(harness.saved().path, item.path);
    assert.deepEqual(JSON.parse(harness.storage.get('readify.player')), legacy);
    harness.player.play(first, 'Book');
    harness.storage.delete('readify.player');
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    reloaded.player.restore(libraryOf(first));
    assert.equal(reloaded.player.current.value.path, first.path);
});

test('seek, pagehide and pause persist position and duration without timeupdate', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 35;
    harness.player.onSeeked();
    assert.equal(harness.saved().time, 35);
    assert.equal(harness.saved().duration_seconds, 120);
    assert.equal(harness.positions.at(-1).position, 35);
    harness.element.currentTime = 36;
    harness.pageEvents.get('pagehide')();
    assert.equal(harness.saved().time, 36);
    harness.element.currentTime = 38;
    harness.player.onPause();
    assert.equal(harness.saved().time, 38);
    assert.equal(harness.progress.at(-1)[1], 38);
});

test('native seeking clamps bounds and immediately saves position and updates system controls', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.actions.seekforward();
    assert.equal(harness.element.currentTime, 30);
    assert.equal(harness.saved().time, 30);
    assert.equal(harness.positions.at(-1).position, 30);
    harness.actions.seekbackward({seekOffset: 45});
    assert.equal(harness.element.currentTime, 0);
    harness.actions.seekto({seekTime: 200});
    assert.equal(harness.element.currentTime, 120);
    harness.actions.seekbackward();
    assert.equal(harness.element.currentTime, 105);
    harness.actions.previoustrack();
    assert.equal(harness.saved().time, 0);
    harness.actions.seekto({seekTime: NaN});
    assert.equal(harness.element.currentTime, 0);
});

test('native scrubbing uses fastSeek when available and falls back to currentTime', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.actions.seekto({seekTime: 10, fastSeek: true});
    assert.equal(harness.element.currentTime, 10);
    const seeks = [];
    harness.element.fastSeek = position => {
        seeks.push(position);
        harness.element.currentTime = position;
    };
    harness.actions.seekto({seekTime: 42, fastSeek: true});
    assert.deepEqual(seeks, [42]);
    assert.equal(harness.saved().time, 42);
    harness.actions.seekto({seekTime: 43});
    assert.deepEqual(seeks, [42]);
    assert.equal(harness.element.currentTime, 43);
});

test('native seeks before metadata loads override pending resume rather than stale source position', () => {
    const harness = setup({resolveHistory: item => ({...item, resume: 40})});
    harness.player.play(second, 'Book');
    harness.actions.seekforward({seekOffset: 20});
    assert.equal(harness.saved().time, 60);
    harness.actions.seekto({seekTime: 250});
    assert.equal(harness.saved().time, 180);
    harness.element.duration = 180;
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 180);
});

test('stop keeps resume position and cannot be undone by a late play promise', async () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 45;
    harness.actions.stop();
    await flush();
    assert.equal(harness.element.paused, true);
    assert.equal(harness.saved().time, 45);
    assert.equal(harness.mediaSession.playbackState, 'none');
    harness.player.onPause();
    assert.equal(harness.mediaSession.playbackState, 'none');
    harness.player.onPlay();
    assert.equal(harness.mediaSession.playbackState, 'none', 'Late play events must not undo stop');
    harness.actions.play();
    await flush();
    assert.equal(harness.mediaSession.playbackState, 'playing');
    assert.equal(harness.element.currentTime, 45);
    harness.actions.pause();
    assert.equal(harness.mediaSession.playbackState, 'paused');
});

test('stop cancels an in-flight next lookup without discarding selection', async () => {
    let resolve;
    const harness = setup({fetchDashboard: () => new Promise(done => { resolve = done; })});
    harness.player.play(first, 'Book');
    await flush();
    const ending = harness.player.onEnded();
    harness.actions.stop();
    resolve({library: libraryOf(first, second)});
    await ending;
    assert.equal(harness.player.current.value.path, first.path);
    assert.equal(harness.mediaSession.playbackState, 'none');
    assert.equal(harness.plays, 1);
});

test('web play, playback speed and final chapter end synchronize native state', async () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    await flush();
    harness.element.emit('loadedmetadata');
    harness.player.onPause();
    harness.player.onPlay();
    assert.equal(harness.mediaSession.playbackState, 'playing');
    harness.element.playbackRate = 1.75;
    harness.player.onRateChange();
    assert.equal(harness.positions.at(-1).playbackRate, 1.75);
    harness.player.playNext.value = false;
    await harness.player.onEnded();
    assert.equal(harness.mediaSession.playbackState, 'paused');
});

test('unsupported media APIs are optional but unexpected registration failures are reported', () => {
    const unsupported = setup({sessionOverrides: {
        setPositionState: undefined,
        setActionHandler() { throw Object.assign(new Error('unsupported'), {name: 'NotSupportedError'}); },
    }});
    unsupported.player.play(first, 'Book');
    assert.doesNotThrow(() => unsupported.element.emit('loadedmetadata'));
    assert.doesNotThrow(() => unsupported.player.onRateChange());
    assert.equal(unsupported.warnings.length, 0);
    const broken = setup({sessionOverrides: {
        setActionHandler() { throw new Error('unexpected failure'); },
    }});
    assert.ok(broken.warnings.some(([message]) => message === 'Could not register media session action'));
});

test('restore falls back to saved metadata, finds renamed fingerprints, and clamps resume to duration', () => {
    const stored = {'readify.playerState': JSON.stringify({
        version: 1, ...first, groupName: 'Old title', time: 500,
    })};
    const fallback = setup({stored});
    fallback.player.restore(libraryOf());
    assert.equal(fallback.player.current.value.title, first.title);
    assert.equal(fallback.player.current.value.groupName, 'Old title');
    fallback.element.emit('loadedmetadata');
    assert.equal(fallback.element.currentTime, 120);
    const renamed = setup({stored});
    renamed.player.restore(libraryOf({...first, path: 'renamed.mp3'}));
    assert.equal(renamed.player.current.value.path, 'renamed.mp3');
    assert.equal(renamed.player.current.value.groupName, 'Book');
    assert.equal(renamed.plays, 0);
});

test('zero history resume is authoritative and missing history can use snapshot fallback', () => {
    const stored = {'readify.playerState': JSON.stringify({version: 1, ...first, time: 50})};
    const reset = setup({stored, resolveHistory: item => ({...item, resume: 0})});
    reset.player.restore(libraryOf(first));
    reset.element.emit('loadedmetadata');
    assert.equal(reset.element.currentTime, 0);
    const absent = setup({stored, resolveHistory: (item, fallbackResume) => ({...item, resume: fallbackResume})});
    absent.player.restore(libraryOf(first));
    absent.element.emit('loadedmetadata');
    assert.equal(absent.element.currentTime, 50);
});

test('replacing a selection removes old metadata callbacks and never saves the old duration as the new one', () => {
    const harness = setup({resolveHistory: item => ({...item, resume: item.path === first.path ? 12 : 24})});
    harness.player.play(first, 'Book');
    harness.player.play(second, 'Book');
    assert.equal(harness.saved().time, 24);
    assert.equal(harness.saved().duration_seconds, 180);
    harness.element.duration = 180;
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 24);
    assert.equal(harness.saved().duration_seconds, 180);
    assert.equal(harness.progress.filter(([item, position]) => item.path === second.path && position === 12).length, 0);
});

test('queue order, remaining queue and auto-next setting survive paused restoration', async () => {
    const harness = setup();
    harness.player.playNext.value = false;
    harness.player.playQueue([{...third, groupName: 'Book'}, {...first, groupName: 'Book'},
        {...second, groupName: 'Book'}]);
    assert.equal(harness.saved().path, third.path);
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    reloaded.player.restore(libraryOf(first, second, third));
    assert.equal(reloaded.player.playNext.value, false);
    assert.equal(reloaded.plays, 0);
    await reloaded.player.onEnded();
    assert.equal(reloaded.player.current.value.path, first.path);
    await reloaded.player.onEnded();
    assert.equal(reloaded.player.current.value.path, second.path);
    await reloaded.player.onEnded();
    assert.equal(reloaded.plays, 2);
});

test('automatic sibling advance respects toggle but explicit media next still works', async () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    await flush();
    harness.player.playNext.value = false;
    await harness.player.onEnded();
    assert.equal(harness.player.current.value.path, first.path);
    harness.actions.nexttrack();
    assert.equal(harness.player.current.value.path, second.path);
    assert.equal(harness.plays, 2);
});

test('foreground updates and active playback refresh preserve newly arrived siblings', async () => {
    let library = libraryOf(first);
    const harness = setup({fetchDashboard: async () => ({library})});
    harness.player.play(first, 'Book');
    await flush();
    library = libraryOf(first, second);
    harness.pageEvents.get('visibilitychange')();
    await flush();
    harness.player.onEnded();
    assert.equal(harness.player.current.value.path, second.path);
    harness.player.updateLibrary(libraryOf(first, second, third));
    harness.player.onEnded();
    assert.equal(harness.player.current.value.path, third.path);
});

test('pending next lookup and outdated refresh cannot hijack a manual selection or fresher library', async () => {
    const requests = [];
    const harness = setup({fetchDashboard: () => new Promise(resolve => requests.push(resolve))});
    harness.player.play(first, 'Book');
    await flush();
    const ending = harness.player.onEnded();
    harness.player.play(third, 'Other');
    requests[0]({library: libraryOf(first, second)});
    await ending;
    assert.equal(harness.player.current.value.path, third.path);
    await flush();
    harness.player.updateLibrary(libraryOf(third, first));
    requests[1]({library: libraryOf(third, second)});
    await flush();
    harness.player.onEnded();
    assert.equal(harness.player.current.value.path, first.path);
});

test('network and playback failures are reported while known next metadata remains usable', async () => {
    const harness = setup({fetchDashboard: async () => { throw Error('offline'); }});
    harness.player.updateLibrary(libraryOf(first, second));
    harness.player.play(first, 'Book');
    await flush();
    assert.ok(harness.errors.some(([message]) => message.includes('fetching library')));
    harness.element.play = () => Promise.reject(Error('NotAllowedError'));
    await harness.player.onEnded();
    await flush();
    assert.equal(harness.player.current.value.path, second.path);
    assert.ok(harness.errors.some(([message]) => message.includes('playing library item')));
    assert.equal(harness.saved().path, second.path);
});

test('late initialization restore does not replace an already selected item', () => {
    const harness = setup({stored: {'readify.playerState': JSON.stringify({version: 1, ...first, time: 20})}});
    harness.player.play(second, 'Book');
    harness.player.restore(libraryOf(first, second));
    assert.equal(harness.player.current.value.path, second.path);
});

test('teardown saves position and removes pending metadata and page lifecycle callbacks', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.unmount();
    harness.element.currentTime = 65;
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 65);
    assert.equal(harness.saved().time, 0);
    assert.equal(harness.pageEvents.size, 0);
});

test('source-change pause is not recorded against the newly selected item', () => {
    const harness = setup();
    Object.defineProperty(harness.element, 'src', {
        set() { harness.player.onPause(); this.currentTime = 0; },
    });
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 42;
    harness.player.play(second, 'Book');
    assert.ok(harness.progress.some(([item, time]) => item.path === first.path && time === 42));
    assert.equal(harness.saved().path, second.path);
    assert.equal(harness.saved().time, 0);
    assert.equal(harness.saved().duration_seconds, 180);
});

test('explicit queue replay starts at zero while restoration uses newer fingerprint history', () => {
    const history = {one: {resume: 95, furthest: 95, duration: 120}};
    const resolveHistory = (item, fallbackResume) => attachListeningHistory(
        fallbackResume === undefined ? item
            : {...item, resume: history[item.fingerprint_sha256]?.resume ?? fallbackResume},
        history,
    );
    const playing = setup({resolveHistory});
    playing.player.playQueue([{...first, resume: 0, groupName: 'Book'}]);
    playing.element.emit('loadedmetadata');
    assert.equal(playing.element.currentTime, 0);
    const reloaded = setup({stored: Object.fromEntries(playing.storage), resolveHistory});
    reloaded.player.restore(libraryOf(first));
    reloaded.element.emit('loadedmetadata');
    assert.equal(reloaded.element.currentTime, 95);
    assert.equal(reloaded.plays, 0);
});

test('previous restarts after three seconds, otherwise loads the previous filename-ordered sibling', async () => {
    const harness = setup({resolveHistory: item => ({...item, resume: item.resume ?? 55})});
    harness.player.updateLibrary(libraryOf(first, second, third));
    harness.player.play({...second, resume: 0}, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 3.01;
    harness.player.previous();
    assert.equal(harness.player.current.value.path, second.path);
    assert.equal(harness.element.currentTime, 0);
    harness.element.currentTime = 3;
    harness.player.previous();
    assert.equal(harness.player.current.value.path, first.path);
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.currentTime, 0, 'Previous chapters restart instead of resuming at the saved end');
    await flush();
});

test('previous and next preserve custom queue order and remain available after restoration', async () => {
    const harness = setup();
    harness.player.playQueue([{...third, groupName: 'Book'}, {...first, groupName: 'Book'},
        {...second, groupName: 'Book'}]);
    await harness.player.next();
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    reloaded.player.restore(libraryOf(first, second, third));
    assert.equal(reloaded.player.canPrevious.value, true);
    reloaded.player.previous();
    assert.equal(reloaded.player.current.value.path, third.path);
    await reloaded.player.next();
    assert.equal(reloaded.player.current.value.path, first.path);
    await reloaded.player.next();
    assert.equal(reloaded.player.current.value.path, second.path);
    assert.equal(reloaded.player.canNext.value, false);
    assert.equal(reloaded.actions.nexttrack, null);
});

test('native action availability follows polls, position, selection and teardown', async () => {
    const harness = setup({fetchDashboard: async () => ({library: libraryOf(first)})});
    assert.equal(harness.actions.play, null);
    harness.player.play(first, 'Book');
    await flush();
    harness.element.emit('loadedmetadata');
    assert.equal(harness.actions.previoustrack, null);
    assert.equal(harness.actions.nexttrack, null);
    harness.element.currentTime = 4;
    harness.tick();
    assert.equal(typeof harness.actions.previoustrack, 'function');
    harness.player.updateLibrary(libraryOf(first, second));
    assert.equal(typeof harness.actions.nexttrack, 'function');
    harness.actions.nexttrack();
    assert.equal(harness.player.current.value.path, second.path);
    assert.equal(harness.actions.nexttrack, null);
    harness.unmount();
    assert.ok(Object.values(harness.actions).every(handler => handler === null));
    assert.equal(harness.mediaSession.metadata, null);
});

test('an exhausted explicit queue never leaks into library siblings, including after reload', async () => {
    const harness = setup();
    harness.player.updateLibrary(libraryOf(first, second));
    harness.player.playQueue([first]);
    await harness.player.onEnded();
    assert.equal(harness.player.canNext.value, false);
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    reloaded.player.restore(libraryOf(first, second));
    await reloaded.player.onEnded();
    assert.equal(reloaded.player.current.value.path, first.path);
    assert.equal(reloaded.plays, 0);
});

test('skip preferences persist, native seekOffset wins, and playback speed survives file changes', async () => {
    const harness = setup();
    harness.player.seekBackward.value = 5;
    harness.player.seekForward.value = 60;
    harness.player.playbackRate.value = 1.5;
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    assert.equal(harness.element.playbackRate, 1.5);
    harness.player.forward();
    assert.equal(harness.element.currentTime, 60);
    harness.actions.seekbackward();
    assert.equal(harness.element.currentTime, 55);
    harness.actions.seekforward({seekOffset: 10});
    assert.equal(harness.element.currentTime, 65);
    harness.player.play(second, 'Book');
    assert.equal(harness.element.playbackRate, 1.5);
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    assert.equal(reloaded.player.seekBackward.value, 5);
    assert.equal(reloaded.player.seekForward.value, 60);
    assert.equal(reloaded.player.playbackRate.value, 1.5);
    await flush();
});

test('invalid saved preferences are reported and cannot set unsafe playback values', () => {
    for (const stored of ['{broken', '{"playbackRate":99,"seekBackward":-1,"seekForward":"30"}']) {
        const harness = setup({stored: {'readify.playback-preferences': stored}});
        assert.equal(harness.player.playbackRate.value, 1);
        assert.equal(harness.player.seekBackward.value, 15);
        assert.equal(harness.player.seekForward.value, 30);
        assert.ok(harness.warnings.length > 0);
        harness.player.playbackRate.value = -1;
        assert.equal(harness.player.playbackRate.value, 1);
    }
});

test('sleep timer pauses at its wall-clock deadline without timeupdate and keeps resume position', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 42;
    harness.player.sleepTimer.value = '15';
    harness.elapse(15 * 60000 - 1);
    assert.equal(harness.element.paused, false);
    harness.elapse(1);
    assert.equal(harness.element.paused, true);
    assert.equal(harness.saved().time, 42);
    assert.equal(harness.player.sleepTimer.value, 'off');
    assert.equal(harness.timeouts.size, 0);
});

test('sleep expiry is checked when background timers were suspended and blocks automatic advance', async () => {
    const harness = setup();
    harness.player.updateLibrary(libraryOf(first, second));
    harness.player.play(first, 'Book');
    harness.player.sleepTimer.value = '15';
    harness.elapse(15 * 60000, {runTimers: false});
    await harness.player.onEnded();
    assert.equal(harness.player.current.value.path, first.path);
    assert.equal(harness.element.paused, true);
    assert.equal(harness.player.sleepTimer.value, 'off');
});

test('chapter-end sleep stops a queue before the next file, even with HTTP suspended', async () => {
    const harness = setup({fetchDashboard: () => new Promise(() => {})});
    harness.player.playQueue([first, second]);
    harness.player.sleepTimer.value = 'chapter';
    await harness.player.onEnded();
    assert.equal(harness.player.current.value.path, first.path);
    assert.equal(harness.element.paused, true);
    assert.equal(harness.player.sleepTimer.value, 'off');
    assert.equal(harness.player.canNext.value, true);
    await harness.player.next();
    assert.equal(harness.player.current.value.path, second.path);
});

test('native navigation and chapter-end sleep use embedded timestamps within one file', async () => {
    const item = {...first, metadata: {chapters: [
        {title: 'One', startTime: 0}, {title: 'Two', startTime: 30}, {title: 'Three', startTime: 60},
    ]}};
    const harness = setup({fetchDashboard: async () => ({library: libraryOf(item)})});
    harness.player.play(item, 'Book');
    harness.element.emit('loadedmetadata');
    harness.element.currentTime = 31;
    harness.player.previous();
    assert.equal(harness.element.currentTime, 0);
    await harness.player.next();
    assert.equal(harness.element.currentTime, 30);
    harness.element.currentTime = 35;
    harness.player.previous();
    assert.equal(harness.element.currentTime, 30);
    harness.player.sleepTimer.value = 'chapter';
    harness.element.currentTime = 61;
    harness.tick();
    assert.equal(harness.element.currentTime, 60);
    assert.equal(harness.element.paused, true);
    assert.equal(harness.player.current.value.path, first.path);
    assert.equal(harness.mediaSession.metadata.chapterInfo[2].startTime, 60);
});

test('sleep timers cancel, replace and clean up without resurrecting on reload', () => {
    const harness = setup();
    harness.player.play(first, 'Book');
    harness.player.sleepTimer.value = '15';
    harness.player.sleepTimer.value = '30';
    assert.equal(harness.timeouts.size, 1);
    harness.elapse(15 * 60000);
    assert.equal(harness.element.paused, false);
    harness.player.sleepTimer.value = 'off';
    assert.equal(harness.timeouts.size, 0);
    harness.player.sleepTimer.value = '60';
    harness.unmount();
    assert.equal(harness.timeouts.size, 0);
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    assert.equal(reloaded.player.sleepTimer.value, 'off');
});

test('web controls and chapter-end sleep remain usable without Media Session support', async () => {
    const harness = setup({mediaSessionSupported: false});
    harness.player.playQueue([first, second]);
    await harness.player.next();
    harness.player.previous();
    assert.equal(harness.player.current.value.path, first.path);
    harness.player.sleepTimer.value = 'chapter';
    await harness.player.onEnded();
    assert.equal(harness.element.paused, true);
    assert.equal(harness.player.current.value.path, first.path);
});

test('queue snapshots stay flat when restoring without the dashboard and reject empty replacements', async () => {
    const harness = setup();
    harness.player.playQueue([first, second, third]);
    const reloaded = setup({stored: Object.fromEntries(harness.storage)});
    reloaded.player.restore();
    await reloaded.player.next();
    assert.ok(reloaded.saved().previousQueue.every(item => !('queue' in item) && !('previousQueue' in item)));
    reloaded.player.playQueue([]);
    assert.equal(reloaded.player.current.value.path, second.path);
    assert.ok(reloaded.warnings.some(([message]) => message === 'Cannot play an empty queue'));
    await reloaded.player.next();
    assert.equal(reloaded.player.current.value.path, third.path);
});
