// Builds the OS-level "now playing" description (notification, lock screen,
// desktop media hub) from a library item. Pure so it can be tested without a browser.
const COVER_SIZES = ['96x96', '256x256', '512x512'];

function clean(value) {
    return typeof value === 'string' && value.trim() ? value.trim() : null;
}

export function embeddedChapters(item) {
    const chapters = item?.metadata?.chapters;
    if (!Array.isArray(chapters)) return [];
    const duration = item.duration_seconds ?? item.duration;
    return chapters.filter(chapter => chapter && Number.isFinite(chapter.startTime)
        && chapter.startTime >= 0 && (!Number.isFinite(duration) || chapter.startTime < duration))
        .sort((left, right) => left.startTime - right.startTime)
        .filter((chapter, index, sorted) => !index || chapter.startTime !== sorted[index - 1].startTime);
}

export function chapterNavigation(item, position) {
    const chapters = embeddedChapters(item);
    const nextIndex = chapters.findIndex(chapter => chapter.startTime > position);
    const index = nextIndex === -1 ? chapters.length - 1 : nextIndex - 1;
    return {
        start: chapters[index]?.startTime ?? 0,
        previous: index > 0 ? chapters[index - 1].startTime : null,
        next: chapters[index + 1]?.startTime ?? null,
    };
}

export function buildMediaMetadata(item) {
    if (!item) return null;
    const name = clean(item.title) || clean(item.name) || '';
    const album = clean(item.groupName);
    const hasPosition = Number.isInteger(item.position) && item.position > 0;
    const title = hasPosition ? `${item.position}. ${name}` : name;
    const artist = clean(item.metadata?.normalized?.artist) || album || '';
    const artwork = item.cover_path
        ? COVER_SIZES.map(sizes => ({
            src: `/library/cover?path=${encodeURIComponent(item.cover_path)}`,
            sizes,
        }))
        : [];
    const metadata = {title, artist, album: album || '', artwork};
    const chapters = embeddedChapters(item);
    if (chapters.length) {
        metadata.chapterInfo = chapters.map((chapter, index) => ({
            title: clean(chapter.title) || `Chapter ${index + 1}`,
            startTime: chapter.startTime,
            artwork,
        }));
    }
    return metadata;
}

export function positionState(audio) {
    const duration = audio?.duration;
    if (!Number.isFinite(duration) || duration <= 0) return null;
    const position = Math.min(Math.max(audio.currentTime || 0, 0), duration);
    return {duration, playbackRate: audio.playbackRate || 1, position};
}
