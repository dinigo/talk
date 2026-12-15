import {fetchDashboard, libraryDownloadUrl} from '../api/client.js';
import {buildMediaMetadata, chapterNavigation, positionState} from './media-session.mjs?v=20261022-4';

const PLAYNEXT_STORAGE_KEY = 'readify.playNext';
const PLAYER_STORAGE_KEY = 'readify.player';
// Kept separate from the legacy key, which podcast history migration removes.
const PLAYER_STATE_KEY = 'readify.playerState';
const PREFERENCES_KEY = 'readify.playback-preferences';
const SKIP_OPTIONS = [5, 10, 15, 30, 45, 60, 90, 120];
const SPEED_OPTIONS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];
const SLEEP_OPTIONS = ['off', 'chapter', '15', '30', '45', '60'];
const {ref, watch} = Vue;

function readStored(key) {
    try {
        return localStorage.getItem(key);
    } catch (err) {
        console.warn('Could not read player preferences', err);
        return null;
    }
}

function writeStored(key, value) {
    try {
        localStorage.setItem(key, value);
    } catch (err) {
        console.warn('Could not save player preferences', err);
    }
}

function libraryEntries(library) {
    const entries = [];
    for (const section of library?.sections || []) {
        for (const group of section.groups || []) {
            for (const [index, item] of (group.items || []).entries()) {
                entries.push({item, index, groupName: group.title || group.name, group});
            }
        }
    }
    return entries;
}

function loadPreferences() {
    try {
        const saved = JSON.parse(readStored(PREFERENCES_KEY) || '{}');
        if (!saved || typeof saved !== 'object' || Array.isArray(saved)) {
            throw new TypeError('Invalid player preferences');
        }
        const preferences = {};
        for (const [key, values, fallback] of [
            ['seekBackward', SKIP_OPTIONS, 15], ['seekForward', SKIP_OPTIONS, 30],
            ['playbackRate', SPEED_OPTIONS, 1],
        ]) {
            const value = saved?.[key];
            if (value !== undefined && !values.includes(value)) {
                console.warn('Invalid player preference', key, value);
            }
            preferences[key] = values.includes(value) ? value : fallback;
        }
        return preferences;
    } catch (err) {
        console.warn('Could not restore player preferences', err);
        return {seekBackward: 15, seekForward: 30, playbackRate: 1};
    }
}

export function usePlayer(audio, onProgress, resolveHistory) {
    const preferences = loadPreferences();
    const current = ref(null);
    const playNext = ref(readStored(PLAYNEXT_STORAGE_KEY) !== 'false');
    const seekBackward = ref(preferences.seekBackward);
    const seekForward = ref(preferences.seekForward);
    const playbackRate = ref(preferences.playbackRate);
    const sleepTimer = ref('off');
    const sleepDeadline = ref(null);
    const canPrevious = ref(false);
    const canNext = ref(false);
    let queue = [];
    let previousQueue = [];
    let isPlayingQueue = false;
    let entries = [];
    const entriesByPath = new Map();
    let selection = 0;
    let libraryRevision = 0;
    let refreshPromise = null;
    let lastRefresh = -Infinity;
    let pendingResume = null;
    let metadataListener = null;
    let changingSource = false;
    let restoredSelection = null;
    let playbackRevision = 0;
    let stopped = false;
    let sleepTimeout = null;
    let chapterSleepAt = null;
    const installedActions = new Map();
    const unsupportedActions = new Set();

    watch(playNext, value => {
        writeStored(PLAYNEXT_STORAGE_KEY, String(value));
        save(audio.value?.currentTime);
    });
    for (const [reference, options, key] of [
        [seekBackward, SKIP_OPTIONS, 'seekBackward'], [seekForward, SKIP_OPTIONS, 'seekForward'],
        [playbackRate, SPEED_OPTIONS, 'playbackRate'],
    ]) {
        watch(reference, (value, oldValue) => {
            if (!options.includes(value)) {
                console.warn('Invalid player preference', key, value);
                reference.value = oldValue;
                return;
            }
            writeStored(PREFERENCES_KEY, JSON.stringify({
                seekBackward: seekBackward.value, seekForward: seekForward.value,
                playbackRate: playbackRate.value,
            }));
            if (key === 'playbackRate' && audio.value) audio.value.playbackRate = playbackRate.value;
            updatePositionState();
        });
    }
    watch(sleepTimer, value => {
        if (sleepTimeout !== null) clearTimeout(sleepTimeout);
        sleepTimeout = null;
        sleepDeadline.value = null;
        chapterSleepAt = null;
        if (!SLEEP_OPTIONS.includes(value)) {
            console.warn('Invalid sleep timer', value);
            sleepTimer.value = 'off';
        } else if (value === 'chapter') {
            armChapterSleep();
        } else if (value !== 'off') {
            sleepDeadline.value = Date.now() + Number(value) * 60000;
            scheduleSleep();
        }
    }, {flush: 'sync'});

    function validItem(item) {
        return item && typeof item === 'object' && typeof item.path === 'string' && item.path.trim();
    }

    function validTime(value) {
        return Number.isFinite(value) && value >= 0 ? value : 0;
    }

    function save(time, {recordProgress = true} = {}) {
        if (!current.value || changingSource) return;
        const position = validTime(pendingResume ?? time);
        const mediaDuration = pendingResume === null ? audio.value?.duration : null;
        const duration = Number.isFinite(mediaDuration) && mediaDuration > 0
            ? mediaDuration : current.value.duration_seconds ?? current.value.duration;
        writeStored(PLAYER_STATE_KEY, JSON.stringify({
            version: 1, ...current.value, time: position, duration_seconds: duration,
            queue, previousQueue, isPlayingQueue, playNext: playNext.value,
        }));
        if (recordProgress) onProgress(current.value, position, duration);
    }

    function load(item, groupName, {autoplay, fallbackResume}) {
        const element = audio.value;
        if (!element || !validItem(item)) return;
        save(element.currentTime, {recordProgress: autoplay});
        item = resolveHistory(withLibraryMetadata({...item, groupName}), fallbackResume);
        const token = ++selection;
        refreshPromise = null;
        if (metadataListener) element.removeEventListener?.('loadedmetadata', metadataListener);
        pendingResume = validTime(item.resume ?? fallbackResume ?? item.time);
        current.value = {...item, name: item.name || item.title};
        if (sleepTimer.value === 'chapter') armChapterSleep();
        metadataListener = () => {
            if (selection !== token) return;
            const duration = element.duration;
            element.currentTime = Number.isFinite(duration) && duration > 0
                ? Math.min(pendingResume, duration) : pendingResume;
            pendingResume = null;
            metadataListener = null;
            updateMediaMetadata();
            save(element.currentTime);
            updatePositionState();
        };
        element.addEventListener('loadedmetadata', metadataListener, {once: true});
        changingSource = true;
        if (!autoplay) element.pause?.();
        element.src = libraryDownloadUrl(item.path);
        element.playbackRate = playbackRate.value;
        changingSource = false;
        updateMediaMetadata();
        save(pendingResume);
        updatePositionState();
        if (autoplay) {
            startPlayback();
        } else if (mediaSession) {
            mediaSession.playbackState = 'paused';
        }
        // Refresh before reaching `ended`: mobile browsers may suspend dashboard
        // requests when locked. Advancing a known sibling must not await HTTP.
        refreshLibrary(true);
    }

    function updateLibrary(value) {
        entries = libraryEntries(value);
        entriesByPath.clear();
        for (const entry of entries) {
            if (!entriesByPath.has(entry.item.path)) entriesByPath.set(entry.item.path, entry);
        }
        libraryRevision++;
        if (current.value) {
            const enriched = withLibraryMetadata(current.value);
            if (enriched !== current.value) {
                current.value = enriched;
                if (restoredSelection === selection && audio.value?.paused) {
                    const position = currentPosition();
                    current.value = resolveHistory(enriched, position);
                    const resume = validTime(current.value.resume ?? position);
                    if (pendingResume !== null) {
                        pendingResume = resume;
                    } else {
                        const duration = audio.value.duration;
                        audio.value.currentTime = Number.isFinite(duration) && duration > 0
                            ? Math.min(resume, duration) : resume;
                    }
                    restoredSelection = null;
                }
                updateMediaMetadata();
                save(currentPosition(), {recordProgress: false});
            }
        }
        updatePositionState();
    }

    function withLibraryMetadata(item) {
        const entry = entriesByPath.get(item.path);
        return entry ? {
            ...item, ...entry.item, resume: item.resume,
            name: entry.item.name || entry.item.title || item.name,
            groupName: entry.groupName || item.groupName,
        } : item;
    }

    function refreshLibrary(force = false) {
        if (!current.value) return Promise.resolve();
        if (refreshPromise) return refreshPromise;
        if (!force && Date.now() - lastRefresh < 30000) return Promise.resolve();
        lastRefresh = Date.now();
        const token = selection;
        const revision = libraryRevision;
        const request = Promise.resolve().then(() => fetchDashboard()).then(result => {
            if (token === selection && revision === libraryRevision) updateLibrary(result.library);
        }).catch(err => console.error('Error fetching library for play-next', err)).finally(() => {
            if (refreshPromise === request) refreshPromise = null;
        });
        refreshPromise = request;
        return request;
    }

    function libraryItem(offset) {
        const entry = entriesByPath.get(current.value?.path);
        if (!entry) return null;
        const item = entry.group.items[entry.index + offset];
        return item ? {item, groupName: entry.groupName} : null;
    }

    function startPlayback() {
        if (expireSleep()) return;
        const token = selection;
        const revision = ++playbackRevision;
        stopped = false;
        try {
            Promise.resolve(audio.value?.play()).then(() => {
                if (token === selection && revision === playbackRevision && mediaSession
                    && !audio.value?.paused) mediaSession.playbackState = 'playing';
            }).catch(err => console.error('Error playing library item', err));
        } catch (err) {
            console.error('Error playing library item', err);
        }
    }

    const mediaSession = typeof navigator !== 'undefined' ? navigator.mediaSession : null;

    function updateMediaMetadata() {
        if (!mediaSession || typeof MediaMetadata === 'undefined') return;
        const metadata = buildMediaMetadata(current.value);
        mediaSession.metadata = metadata ? new MediaMetadata(metadata) : null;
    }

    function updatePositionState() {
        const navigation = chapterNavigation(current.value, currentPosition());
        canPrevious.value = Boolean(current.value && (currentPosition() > 0
            || navigation.previous !== null || (isPlayingQueue ? previousQueue.length : libraryItem(-1))));
        canNext.value = Boolean(current.value && (navigation.next !== null
            || (isPlayingQueue ? queue.length : libraryItem(1))));
        updateMediaActions();
        if (pendingResume !== null) return;
        const state = positionState(audio.value);
        if (!mediaSession?.setPositionState || !state) return;
        try {
            mediaSession.setPositionState(state);
        } catch (err) {
            console.warn('Could not update media session position', err);
        }
    }

    function play(item, groupName) {
        queue = [];
        previousQueue = [];
        isPlayingQueue = false;
        load(item, groupName, {autoplay: true});
    }

    function playQueue(items) {
        const playable = items.filter(validItem);
        if (!playable.length) {
            console.warn('Cannot play an empty queue');
            return;
        }
        queue = playable;
        previousQueue = [];
        isPlayingQueue = true;
        const next = queue.shift();
        load(next, next.groupName, {autoplay: true});
    }

    // Identity is independent of fingerprint history; history still resolves the
    // authoritative resume position. Restoration never starts playback.
    function restore(value, fallbackSelection = null) {
        updateLibrary(value);
        let saved;
        if (current.value) {
            if (!value || restoredSelection !== selection || !audio.value?.paused) return;
            saved = {version: 1, ...current.value,
                time: pendingResume ?? audio.value.currentTime, queue, previousQueue,
                isPlayingQueue, playNext: playNext.value};
        } else {
            try {
                saved = JSON.parse(readStored(PLAYER_STATE_KEY) || readStored(PLAYER_STORAGE_KEY));
            } catch (err) {
                console.warn('Could not restore player state', err);
            }
        }
        if (saved && (!validItem(saved) || (saved.version !== undefined && saved.version !== 1))) {
            console.warn('Could not restore invalid player state');
            saved = null;
        }
        if (!saved) saved = fallbackSelection;
        if (!saved || !validItem(saved)) return;
        if (saved.version === 1) {
            queue = Array.isArray(saved.queue) ? saved.queue.filter(validItem) : [];
            previousQueue = Array.isArray(saved.previousQueue) ? saved.previousQueue.filter(validItem) : [];
            isPlayingQueue = saved.isPlayingQueue === true;
            if (typeof saved.playNext === 'boolean') playNext.value = saved.playNext;
        }
        const entry = entriesByPath.get(saved.path)
            || entries.find(entry => saved.fingerprint_sha256
                && entry.item.fingerprint_sha256 === saved.fingerprint_sha256);
        const fallback = {...saved};
        for (const key of ['resume', 'queue', 'previousQueue', 'isPlayingQueue', 'playNext', 'version', 'time']) {
            delete fallback[key];
        }
        load(entry?.item || fallback, entry?.groupName || saved.groupName,
            {autoplay: false, fallbackResume: validTime(saved.time)});
        restoredSelection = value ? null : selection;
    }

    // Throttle writes to localStorage to roughly once per second.
    let lastSaved = 0;

    function onTimeUpdate() {
        if (expireSleep()) return;
        const now = Date.now();
        if (now - lastSaved < 1000) return;
        lastSaved = now;
        save(audio.value.currentTime);
        updatePositionState();
        refreshLibrary();
    }

    function onPause() {
        save(audio.value?.currentTime);
        if (changingSource) return;
        playbackRevision++;
        if (mediaSession) mediaSession.playbackState = stopped ? 'none' : 'paused';
    }

    function onPlay() {
        if (audio.value?.paused) return;
        if (expireSleep()) return;
        stopped = false;
        updateMediaMetadata();
        if (mediaSession) mediaSession.playbackState = 'playing';
        updatePositionState();
    }

    // Moves to the next queued or sibling item. `force` skips the "Auto play next" toggle,
    // which only governs automatic advance, not an explicit next-track press.
    async function advance({force}) {
        if (force) {
            const nextChapter = chapterNavigation(current.value, currentPosition()).next;
            if (nextChapter !== null) {
                seekTo(nextChapter);
                return;
            }
        }
        if (isPlayingQueue) {
            const queued = queue.shift();
            if (queued) {
                previousQueue.push({...current.value, resume: 0});
                load(queued, queued.groupName, {autoplay: true});
            }
            return;
        }
        if (!force && !playNext.value) return;
        const token = selection;
        const revision = playbackRevision;
        let next = libraryItem(1);
        if (!next) {
            await refreshLibrary(true);
            if (token !== selection || revision !== playbackRevision) return;
            next = libraryItem(1);
        }
        if (next) play(next.item, next.groupName);
    }

    async function onEnded() {
        if (!current.value) return;
        save(audio.value.currentTime);
        if (mediaSession) mediaSession.playbackState = 'paused';
        if (sleepTimer.value === 'chapter') {
            sleepTimer.value = 'off';
            pause();
            return;
        }
        if (expireSleep()) return;
        await advance({force: false});
    }

    function onSeeked() {
        if (expireSleep()) return;
        save(audio.value.currentTime);
        updatePositionState();
    }

    function currentPosition() {
        return pendingResume ?? audio.value?.currentTime ?? 0;
    }

    function seekTo(time, fast = false) {
        const element = audio.value;
        if (!element || !current.value || !Number.isFinite(time)) return;
        const duration = pendingResume === null ? element.duration
            : current.value.duration_seconds ?? current.value.duration;
        const position = Math.max(0, Number.isFinite(duration) && duration > 0
            ? Math.min(time, duration) : time);
        if (pendingResume !== null) {
            pendingResume = position;
        } else if (fast && typeof element.fastSeek === 'function') {
            element.fastSeek(position);
        } else {
            element.currentTime = position;
        }
        save(position);
        updatePositionState();
    }

    function previous() {
        if (!current.value) return;
        const position = currentPosition();
        const navigation = chapterNavigation(current.value, position);
        if (position - navigation.start > 3) {
            seekTo(navigation.start);
        } else if (navigation.previous !== null) {
            seekTo(navigation.previous);
        } else if (isPlayingQueue) {
            const item = previousQueue.pop();
            if (item) {
                queue.unshift({...current.value, resume: 0});
                load({...item, resume: 0}, item.groupName, {autoplay: true});
            } else {
                seekTo(0);
            }
        } else {
            const entry = libraryItem(-1);
            if (entry) load({...entry.item, resume: 0}, entry.groupName, {autoplay: true});
            else seekTo(0);
        }
    }

    function pause() {
        audio.value?.pause();
        onPause();
    }

    function stop() {
        stopped = true;
        pause();
    }

    function armChapterSleep() {
        chapterSleepAt = chapterNavigation(current.value, currentPosition()).next;
    }

    function scheduleSleep() {
        sleepTimeout = setTimeout(() => {
            sleepTimeout = null;
            if (!expireSleep() && sleepDeadline.value !== null) scheduleSleep();
        }, Math.max(0, sleepDeadline.value - Date.now()));
    }

    function expireSleep() {
        const timedOut = sleepDeadline.value !== null && Date.now() >= sleepDeadline.value;
        const chapterEnded = sleepTimer.value === 'chapter' && chapterSleepAt !== null
            && currentPosition() >= chapterSleepAt;
        if (!timedOut && !chapterEnded) return false;
        const boundary = chapterEnded ? chapterSleepAt : null;
        sleepTimer.value = 'off';
        if (boundary !== null) seekTo(boundary);
        pause();
        return true;
    }

    const next = () => advance({force: true});
    const backward = () => seekTo(currentPosition() - seekBackward.value);
    const forward = () => seekTo(currentPosition() + seekForward.value);
    const handlers = {
        play: startPlayback, pause, stop,
        seekbackward: details => seekTo(currentPosition() - (details?.seekOffset || seekBackward.value)),
        seekforward: details => seekTo(currentPosition() + (details?.seekOffset || seekForward.value)),
        seekto: details => seekTo(details?.seekTime, details?.fastSeek),
        previoustrack: previous, nexttrack: next,
    };

    function updateMediaActions() {
        if (!mediaSession) return;
        for (const [action, handler] of Object.entries(handlers)) {
            const enabled = current.value && (action !== 'nexttrack' || canNext.value)
                && (action !== 'previoustrack' || canPrevious.value);
            const value = enabled ? handler : null;
            if (unsupportedActions.has(action) || installedActions.get(action) === value) continue;
            try {
                mediaSession.setActionHandler(action, value);
                installedActions.set(action, value);
            } catch (err) {
                if (err.name === 'NotSupportedError') unsupportedActions.add(action);
                else console.warn('Could not register media session action', action, err);
            }
        }
    }

    updateMediaActions();

    const savePosition = () => save(audio.value?.currentTime);
    const onVisibilityChange = () => {
        expireSleep();
        savePosition();
        if (document.visibilityState === 'visible') {
            updateMediaMetadata();
            refreshLibrary(true);
        }
    };
    if (typeof window !== 'undefined') window.addEventListener('pagehide', savePosition);
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibilityChange);
    Vue.onBeforeUnmount?.(() => {
        savePosition();
        selection++;
        if (sleepTimeout !== null) clearTimeout(sleepTimeout);
        if (mediaSession) {
            for (const action of installedActions.keys()) {
                try {
                    mediaSession.setActionHandler(action, null);
                } catch (err) {
                    console.warn('Could not clear media session action', action, err);
                }
            }
            mediaSession.metadata = null;
            mediaSession.playbackState = 'none';
        }
        if (metadataListener) audio.value?.removeEventListener?.('loadedmetadata', metadataListener);
        if (typeof window !== 'undefined') window.removeEventListener('pagehide', savePosition);
        if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibilityChange);
    });

    function onRateChange() {
        if (SPEED_OPTIONS.includes(audio.value?.playbackRate)) playbackRate.value = audio.value.playbackRate;
        updatePositionState();
    }

    return {current, playNext, play, playQueue, restore, updateLibrary, previous, next, backward, forward,
        canPrevious, canNext, seekBackward, seekForward, playbackRate, sleepTimer, sleepDeadline,
        onTimeUpdate, onPlay, onPause, onEnded, onSeeked, onRateChange};
}
