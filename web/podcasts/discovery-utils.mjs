export function formatDuration(seconds) {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—';
    const total = Math.floor(seconds);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const remainingSeconds = total % 60;
    if (hours) return `${hours}:${String(minutes).padStart(2, '0')}:${String(remainingSeconds).padStart(2, '0')}`;
    return `${minutes}:${String(remainingSeconds).padStart(2, '0')}`;
}

export function formatAddedAge(createdAt, now = new Date()) {
    const added = new Date(createdAt);
    if (Number.isNaN(added.getTime())) return '—';
    const elapsed = Math.max(0, now.getTime() - added.getTime());
    if (elapsed < 60 * 60 * 1000) return 'New';
    if (elapsed < 24 * 60 * 60 * 1000) return `${Math.floor(elapsed / (60 * 60 * 1000))}h`;
    if (elapsed <= 7 * 24 * 60 * 60 * 1000) return `${Math.floor(elapsed / (24 * 60 * 60 * 1000))}d`;
    return [
        added.getFullYear(),
        String(added.getMonth() + 1).padStart(2, '0'),
        String(added.getDate()).padStart(2, '0'),
    ].join('-');
}

export function isFresh(createdAt, now = new Date()) {
    const added = new Date(createdAt);
    return !Number.isNaN(added.getTime())
        && now.getTime() - added.getTime() >= 0
        && now.getTime() - added.getTime() < 24 * 60 * 60 * 1000;
}

export function isEpisodePlayed({duration, furthest = 0, manualPlayed = null}) {
    if (manualPlayed !== null && manualPlayed !== undefined) return manualPlayed;
    if (!Number.isFinite(duration) || duration <= 0) return false;
    return furthest / duration >= 0.95 || (furthest > 0 && duration - furthest <= 5 * 60);
}

export function sortEpisodes(episodes, field, order) {
    const direction = order === -1 ? -1 : 1;
    return [...episodes].sort((left, right) => {
        const first = left[field] ?? '';
        const second = right[field] ?? '';
        if (typeof first === 'number' && typeof second === 'number') {
            return direction * (first - second);
        }
        return direction * String(first).localeCompare(String(second));
    });
}

export function startPlaybackQueue(episodes) {
    const firstUnplayed = episodes.findIndex(episode => !isEpisodePlayed({
        duration: episode.duration_seconds ?? episode.duration,
        furthest: episode.furthest,
        manualPlayed: episode.manualPlayed,
    }));
    return episodes.slice(firstUnplayed === -1 ? 0 : firstUnplayed);
}

export function recordListeningProgress(history, episode, resume, duration) {
    if (!episode.fingerprint_sha256) return history;
    const previous = history[episode.fingerprint_sha256] || {};
    const position = Math.max(0, Number.isFinite(resume) ? resume : 0);
    return {
        ...history,
        [episode.fingerprint_sha256]: {
            ...previous,
            resume: position,
            lastPlayedAt: position !== previous.resume ? Date.now() : previous.lastPlayedAt,
            furthest: Math.max(previous.furthest || 0, position),
            duration: Number.isFinite(duration) && duration > 0 ? duration : previous.duration,
        },
    };
}

export function lastListenedSelection(library, history) {
    const entries = new Map();
    for (const section of library?.sections || []) {
        for (const group of section.groups || []) {
            for (const item of group.items || []) {
                if (!entries.has(item.fingerprint_sha256)) {
                    entries.set(item.fingerprint_sha256, {...item, groupName: group.title || group.name});
                }
            }
        }
    }
    let selection = null;
    let latest = -1;
    for (const [fingerprint, progress] of Object.entries(history)) {
        const item = entries.get(fingerprint);
        if (!item || !Number.isFinite(progress?.resume) || progress.resume < 0) continue;
        const timestamp = Number.isFinite(progress.lastPlayedAt) ? progress.lastPlayedAt : 0;
        if (timestamp < latest) continue;
        latest = timestamp;
        selection = {...item, time: progress.resume};
    }
    return selection;
}

export function setManualPlayed(history, fingerprint, played) {
    if (!fingerprint) return history;
    return {
        ...history,
        [fingerprint]: {...history[fingerprint], manualPlayed: played},
    };
}

export function migrateLegacyPlayer(history, legacyPlayer, episodes) {
    if (!legacyPlayer?.path) return history;
    const episode = episodes.find(candidate => candidate.path === legacyPlayer.path
        && candidate.fingerprint_sha256);
    if (!episode) return history;
    // Skip if this fingerprint already has a history record so a repeated
    // migration call (e.g. before the legacy key is cleared) never clobbers
    // progress recorded since the first successful migration.
    if (history[episode.fingerprint_sha256]) return history;
    return recordListeningProgress(
        history, episode, legacyPlayer.time, episode.duration_seconds,
    );
}

export function attachListeningHistory(episode, history) {
    const progress = history[episode.fingerprint_sha256] || {};
    return {
        ...episode,
        resume: episode.resume ?? progress.resume ?? 0,
        furthest: progress.furthest || 0,
        duration: progress.duration || episode.duration_seconds,
        manualPlayed: progress.manualPlayed ?? null,
        played: isEpisodePlayed({
            duration: progress.duration || episode.duration_seconds,
            furthest: progress.furthest,
            manualPlayed: progress.manualPlayed,
        }),
    };
}
