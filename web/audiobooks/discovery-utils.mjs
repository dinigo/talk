import {attachListeningHistory, isEpisodePlayed} from '../podcasts/discovery-utils.mjs';

function chapterFilename(chapter) {
    return chapter.filename || chapter.path.split('/').pop();
}

const chapterFilenameOrder = new Intl.Collator('en', {numeric: true});

function chapterTags(chapter) {
    const normalized = chapter.metadata?.normalized || {};
    return [normalized.genre, ...(Object.values(chapter.metadata?.tags || {}))]
        .filter(value => typeof value === 'string' && value.trim());
}

// Track tags may read "3" or "3/12"; filenames carry no authority over numbering.
export function chapterNumber(chapter, position) {
    const track = parseInt(chapter.metadata?.normalized?.track, 10);
    return Number.isFinite(track) && track > 0 ? track : position + 1;
}

// Drops a leading track number plus separator ("14. ", "02 — ", "3) ") and any other
// leading punctuation; a bare number without separator ("1984") is kept.
const LEADING_NUMBERING = /^[^\p{L}\p{N}]*(?:\d+\s*[^\p{L}\p{N}\s]+\s*)?[^\p{L}\p{N}]*/u;

export function chapterDisplayTitle(chapter) {
    const title = chapter.metadata?.normalized?.title || chapter.title || '';
    return title.replace(LEADING_NUMBERING, '') || title;
}

export function audiobookStatus(chapters, played) {
    if (played) return 'completed';
    const started = chapters.some(chapter =>
        chapter.played || (Number.isFinite(chapter.furthest) && chapter.furthest > 0));
    return started ? 'started' : 'new';
}

// Library groups expose the extracted cover's filename, not a public URL.
export function audiobookCoverUrl(group) {
    if (typeof group.cover !== 'string' || !group.cover.trim() || !group.path) return null;
    return `/library/cover?path=${encodeURIComponent(`${group.path}/${group.cover}`)}`;
}

export function coverUrlForItem(sections, itemPath) {
    if (!itemPath) return null;
    const audiobooks = (sections || []).find(section => section.name === 'audiobooks');
    const group = (audiobooks?.groups || []).find(g => (g.items || []).some(item => item.path === itemPath));
    return group ? audiobookCoverUrl(group) : null;
}

// A book completes when every chapter's measured/manual progress says so, or
// when a separate book-level override says so. The override never touches
// chapter listening history, so reopening a manually completed book (or the
// reverse) leaves each chapter's own progress untouched.
export function isBookPlayed(chapters, manualPlayed) {
    if (manualPlayed !== null && manualPlayed !== undefined) return manualPlayed;
    if (!chapters.length) return false;
    const durations = chapters.map(chapter => chapter.duration);
    if (durations.some(duration => !Number.isFinite(duration) || duration <= 0)) {
        return chapters.every(chapter => chapter.played);
    }
    const duration = durations.reduce((total, value) => total + value, 0);
    const furthest = chapters.reduce((total, chapter) => {
        if (chapter.manualPlayed === true) return total + chapter.duration;
        if (chapter.manualPlayed === false) return total;
        return total + Math.min(chapter.duration, Math.max(0, chapter.furthest || 0));
    }, 0);
    return isEpisodePlayed({duration, furthest});
}

export function buildAudiobookRows(groups, listeningHistory, bookOverrides = {}) {
    return groups.map(group => {
        const orderedItems = [...group.items]
            .sort((left, right) => {
                const leftName = chapterFilename(left);
                const rightName = chapterFilename(right);
                return leftName < rightName ? -1 : leftName > rightName ? 1 : 0;
            });
        const firstChapter = orderedItems[0] || {};
        const title = group.title || firstChapter.metadata?.normalized?.album || group.name;
        orderedItems.sort((left, right) =>
            chapterFilenameOrder.compare(chapterFilename(left), chapterFilename(right)));
        const chapters = orderedItems.map((item, position) => ({
            ...attachListeningHistory(item, listeningHistory), groupName: title,
            number: chapterNumber(item, position), displayTitle: chapterDisplayTitle(item),
        }));
        const author = firstChapter.metadata?.normalized?.artist || 'Unknown author';
        const knownDurations = chapters
            .map(chapter => chapter.duration_seconds)
            .filter(Number.isFinite);
        const manualPlayed = bookOverrides[group.path]?.manualPlayed ?? null;
        const played = isBookPlayed(chapters, manualPlayed);
        return {
            ...group,
            title,
            cover_url: audiobookCoverUrl(group),
            author,
            chapters,
            chapter_count: chapters.length,
            duration_seconds: knownDurations.length === chapters.length
                ? knownDurations.reduce((sum, duration) => sum + duration, 0)
                : null,
            manualPlayed,
            played,
            status: audiobookStatus(chapters, played),
            tags: [...new Set(chapters.flatMap(chapterTags))].sort(),
        };
    });
}

// Stores book-level completion overrides keyed by book path, entirely
// separate from the fingerprint-keyed chapter listening history.
export function setBookManualPlayed(bookOverrides, path, played) {
    if (!path) return bookOverrides;
    return {
        ...bookOverrides,
        [path]: {...bookOverrides[path], manualPlayed: played},
    };
}

// Forgets all listening progress for a book: every chapter's fingerprint-keyed history
// entry and the book-level completion override.
export function resetBookProgress(history, bookOverrides, book) {
    const fingerprints = new Set(book.chapters.map(chapter => chapter.fingerprint_sha256).filter(Boolean));
    const {[book.path]: removed, ...overrides} = bookOverrides;
    return {
        history: Object.fromEntries(Object.entries(history).filter(([key]) => !fingerprints.has(key))),
        overrides,
    };
}

// Returns the chosen chapter plus its natural filename-order continuation, for
// manual chapter playback that keeps going into the rest of the book. Played chapters in the queue start at 0 instead of their saved end position, which
// would end instantly and get skipped. The chosen chapter (or all of them with
// `fromStart`) restarts too; partial progress on unplayed chapters is kept.
export function queueChapterContinuation(chapters, chapter, {fromStart = false} = {}) {
    const index = chapters.findIndex(candidate => candidate.path === chapter.path);
    return chapters.slice(index === -1 ? 0 : index).map((candidate, position) =>
        candidate.played || (fromStart && position === 0) ? {...candidate, resume: 0} : candidate);
}

function percent(position, duration) {
    if (!Number.isFinite(duration) || duration <= 0) return 0;
    return Math.min(100, Math.max(0, Math.round((position / duration) * 100)));
}

// Where "play" should land for a book: a finished book restarts from chapter 1, a
// started one resumes the last chapter with saved progress (else the first unplayed),
// and a new one starts at chapter 1. Positions follow chapter filename order.
export function audiobookResume(book) {
    const chapters = book.chapters || [];
    if (!chapters.length) return null;
    const mode = book.played ? 'restart' : book.status === 'started' ? 'continue' : 'start';
    let target = chapters[0];
    if (mode === 'continue') {
        target = chapters.findLast(chapter => !chapter.played && chapter.resume > 0)
            ?? chapters.find(chapter => !chapter.played) ?? chapters[0];
    }
    const chapterDuration = Number.isFinite(target.duration_seconds) ? target.duration_seconds : null;
    const saved = mode === 'continue' ? Math.max(0, target.resume || 0) : 0;
    const chapterPosition = chapterDuration === null ? saved : Math.min(saved, chapterDuration);
    const before = chapters.slice(0, chapters.indexOf(target))
        .reduce((total, chapter) => total + (Number.isFinite(chapter.duration_seconds) ? chapter.duration_seconds : 0), 0);
    const bookPosition = before + chapterPosition;
    return {
        mode,
        chapter: target,
        chapterPosition,
        chapterDuration,
        chapterPercent: percent(chapterPosition, chapterDuration),
        bookPosition,
        bookDuration: book.duration_seconds,
        bookPercent: percent(bookPosition, book.duration_seconds),
        queue: queueChapterContinuation(chapters, target, {fromStart: mode !== 'continue'}),
    };
}

export function chapterProgressPercent(chapter) {
    const duration = chapter.duration ?? chapter.duration_seconds;
    if (Number.isFinite(chapter.resume) && Number.isFinite(duration) && duration > 0) {
        return Math.min(100, Math.max(0, chapter.resume / duration * 100));
    }
    if (chapter.played) return 100;
    return 0;
}

export function filterAudiobooks(books, {search = '', authors = [], status = 'all', hideCompleted = false}) {
    const query = search.trim().toLocaleLowerCase();
    return books.filter(book => {
        if (authors.length && !authors.includes(book.author)) return false;
        if (hideCompleted && book.played) return false;
        if (status !== 'all' && book.status !== status) return false;
        if (!query) return true;
        return [book.title, book.author, ...book.tags, ...book.chapters.map(chapter => chapter.title)]
            .some(value => typeof value === 'string'
                && value.toLocaleLowerCase().includes(query));
    });
}

export function sortAudiobooks(books) {
    return [...books].sort((left, right) =>
        (Date.parse(right.created_at) || 0) - (Date.parse(left.created_at) || 0));
}
