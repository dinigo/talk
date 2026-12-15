import assert from 'node:assert/strict';
import test from 'node:test';

import {
    audiobookCoverUrl, audiobookResume, resetBookProgress, audiobookStatus, chapterProgressPercent, buildAudiobookRows, coverUrlForItem, filterAudiobooks, queueChapterContinuation,
    setBookManualPlayed, sortAudiobooks,
} from '../../../../web/audiobooks/discovery-utils.mjs';
import {startPlaybackQueue} from '../../../../web/podcasts/discovery-utils.mjs';

const groups = [
    {
        name: 'The Odyssey',
        path: 'audiobooks/the-odyssey',
        created_at: '2026-09-09T12:00:00Z',
        items: [
            {
                path: 'audiobooks/the-odyssey/10.mp3',
                title: '10 — Home',
                duration_seconds: 600,
                fingerprint_sha256: 'odyssey-10',
                metadata: {normalized: {artist: 'Homer', genre: 'Classics', track: '10'}},
            },
            {
                path: 'audiobooks/the-odyssey/02.mp3',
                title: '02 — The Sea',
                duration_seconds: 300,
                fingerprint_sha256: 'odyssey-02',
                metadata: {normalized: {artist: 'Homer', genre: 'Classics', track: '2'}},
            },
        ],
    },
    {
        name: 'Ada',
        path: 'audiobooks/ada',
        created_at: '2026-09-08T12:00:00Z',
        items: [{
            path: 'audiobooks/ada/01.mp3',
            title: '01 — Start',
            duration_seconds: 60,
            fingerprint_sha256: 'ada-01',
            metadata: {normalized: {artist: 'Ada Lovelace', genre: 'Biography', track: '1'}},
        }],
    },
];

test('builds extracted cover URLs from folder paths and encodes special characters', () => {
    const group = {
        name: 'Book', path: 'audiobooks/El mar — José & Ana #1', cover: 'cover art.png', items: [],
    };
    const url = audiobookCoverUrl(group);
    assert.equal(url, `/library/cover?path=${encodeURIComponent(`${group.path}/${group.cover}`)}`);
    assert.equal(new URL(url, 'https://read.example').searchParams.get('path'),
        `${group.path}/${group.cover}`);
    assert.equal(buildAudiobookRows([group], {})[0].cover_url, url);
    assert.equal(audiobookCoverUrl({path: 'audiobooks', cover: 'cover.jpg'}),
        '/library/cover?path=audiobooks%2Fcover.jpg');
});

test('books without extracted covers retain their chapter list without a broken image URL', () => {
    for (const cover of [undefined, null, '', '   ', 42]) {
        const [book] = buildAudiobookRows([{...groups[0], cover}], {});
        assert.equal(book.cover_url, null);
        assert.equal(book.chapters.length, 2);
    }
    assert.equal(audiobookCoverUrl({cover: 'cover.png'}), null);
});

test('builds book rows from cached chapter metadata in filename order', () => {
    const [odyssey] = buildAudiobookRows(groups, {
        'odyssey-02': {furthest: 300, duration: 300},
    });

    assert.deepEqual(odyssey.chapters.map(chapter => chapter.title), ['02 — The Sea', '10 — Home']);
    assert.equal(odyssey.author, 'Homer');
    assert.equal(odyssey.chapter_count, 2);
    assert.equal(odyssey.duration_seconds, 900);
    assert.deepEqual(odyssey.tags, ['Classics']);
    assert.equal(odyssey.played, false);
    assert.equal(odyssey.status, 'started');
    assert.equal(buildAudiobookRows(groups, {})[0].status, 'new');
});

test('uses the first filename album for the book and preserves chapter labels and queue order', () => {
    const group = {
        name: 'Folder name', path: 'audiobooks/book',
        items: [
            {filename: '02.mp3', path: 'audiobooks/book/02.mp3', title: 'Apple',
                metadata: {normalized: {album: 'Wrong title', track: '1'}}},
            {filename: '01.mp3', path: 'audiobooks/book/01.mp3', title: 'Zebra',
                metadata: {normalized: {album: 'Book metadata title', track: '9'}}},
        ],
    };
    const [book] = buildAudiobookRows([group], {});
    assert.equal(book.title, 'Book metadata title');
    assert.deepEqual(book.chapters.map(chapter => chapter.groupName),
        ['Book metadata title', 'Book metadata title']);
    assert.deepEqual(book.chapters.map(chapter => chapter.title), ['Zebra', 'Apple']);
    assert.deepEqual(startPlaybackQueue(book.chapters).map(chapter => chapter.path), [
        'audiobooks/book/01.mp3', 'audiobooks/book/02.mp3',
    ]);
    assert.deepEqual(queueChapterContinuation(book.chapters, book.chapters[0])
        .map(chapter => chapter.title), ['Zebra', 'Apple']);
    assert.equal(filterAudiobooks([book], {search: 'metadata title'}).length, 1);
    assert.equal(filterAudiobooks([book], {search: 'Zebra'}).length, 1);
    assert.equal(group.items[0].filename, '02.mp3'); // Sorting must not mutate the API payload.
});

test('uses the served book title and falls back safely for missing first-file metadata', () => {
    assert.equal(buildAudiobookRows([{...groups[0], title: 'Served title'}], {})[0].title,
        'Served title');
    const [book] = buildAudiobookRows([{
        name: 'Fallback folder', path: 'audiobooks/fallback',
        items: [
            {path: 'audiobooks/fallback/02.mp3', title: 'Second',
                metadata: {normalized: {album: 'Later album'}}},
            {path: 'audiobooks/fallback/01.mp3', title: 'First'},
        ],
    }], {});
    assert.equal(book.title, 'Fallback folder');
    assert.deepEqual(book.chapters.map(chapter => chapter.title), ['First', 'Second']);
    assert.equal(buildAudiobookRows([{name: 'Empty', items: []}], {})[0].title, 'Empty');
});

test('filters books by text, author, state, and completion visibility', () => {
    const books = buildAudiobookRows(groups, {
        'odyssey-02': {manualPlayed: true},
        'odyssey-10': {manualPlayed: true},
    });

    assert.deepEqual(
        filterAudiobooks(books, {
            search: 'start', authors: [], status: 'all', hideCompleted: false,
        }).map(book => book.title),
        ['Ada'],
    );
    assert.deepEqual(
        filterAudiobooks(books, {
            search: '', authors: ['Homer'], status: 'completed', hideCompleted: false,
        }).map(book => book.title),
        ['The Odyssey'],
    );
    assert.deepEqual(
        filterAudiobooks(books, {
            search: '', authors: [], status: 'all', hideCompleted: true,
        }).map(book => book.title),
        ['Ada'],
    );

    // Author multi-select in isolation, without any other active filter.
    assert.deepEqual(
        filterAudiobooks(books, {
            search: '', authors: ['Ada Lovelace'], status: 'all', hideCompleted: false,
        }).map(book => book.title),
        ['Ada'],
    );

    // Status filtering distinguishes untouched and partially listened books.
    assert.deepEqual(
        filterAudiobooks(books, {
            search: '', authors: [], status: 'new', hideCompleted: false,
        }).map(book => book.title),
        ['Ada'],
    );
    const startedBooks = buildAudiobookRows(groups, {'odyssey-02': {furthest: 30, duration: 300}});
    assert.deepEqual(
        filterAudiobooks(startedBooks, {
            search: '', authors: [], status: 'started', hideCompleted: false,
        }).map(book => book.title),
        ['The Odyssey'],
    );

    // Text search also matches book tags and individual chapter titles, not just the title/author.
    assert.deepEqual(
        filterAudiobooks(books, {
            search: 'classics', authors: [], status: 'all', hideCompleted: false,
        }).map(book => book.title),
        ['The Odyssey'],
    );
    assert.deepEqual(
        filterAudiobooks(books, {
            search: 'the sea', authors: [], status: 'all', hideCompleted: false,
        }).map(book => book.title),
        ['The Odyssey'],
    );
});

test('sorts books newest-first without changing the original list or sorting missing dates first', () => {
    const books = buildAudiobookRows(groups, {});
    const original = [...books];
    assert.deepEqual(sortAudiobooks([...books, {title: 'Unknown'}]).map(book => book.title),
        ['The Odyssey', 'Ada', 'Unknown']);
    assert.deepEqual(books, original);
});

test('completes a book from aggregate chapter progress or an independent manual override', () => {
    const allChaptersUnplayed = buildAudiobookRows(groups, {});
    assert.equal(allChaptersUnplayed[0].played, false);

    const allChaptersPlayed = buildAudiobookRows(groups, {
        'odyssey-02': {manualPlayed: true},
        'odyssey-10': {manualPlayed: true},
    });
    assert.equal(allChaptersPlayed[0].played, true);

    const manuallyCompleted = buildAudiobookRows(groups, {}, {
        'audiobooks/the-odyssey': {manualPlayed: true},
    });
    assert.equal(manuallyCompleted[0].played, true);
    // Manually completing the book must not mark its chapters as played.
    assert.deepEqual(manuallyCompleted[0].chapters.map(chapter => chapter.played), [false, false]);

    const manuallyReopened = buildAudiobookRows(groups, {
        'odyssey-02': {manualPlayed: true},
        'odyssey-10': {manualPlayed: true},
    }, {
        'audiobooks/the-odyssey': {manualPlayed: false},
    });
    assert.equal(manuallyReopened[0].played, false);
    assert.deepEqual(manuallyReopened[0].chapters.map(chapter => chapter.played), [true, true]);
});

test('completes a book when aggregate measured progress reaches the playback threshold', () => {
    const [almostComplete] = buildAudiobookRows(groups, {
        'odyssey-02': {furthest: 300, duration: 300},
        'odyssey-10': {furthest: 555, duration: 600},
    });

    assert.equal(almostComplete.played, true);
    assert.equal(almostComplete.status, 'completed');
});

test('reports new, started, and completed audiobook statuses', () => {
    assert.equal(audiobookStatus([], false), 'new');
    assert.equal(audiobookStatus([{furthest: 1, played: false}], false), 'started');
    assert.equal(audiobookStatus([{furthest: 0, played: false}], true), 'completed');
});

test('sets a book-level manual override without touching chapter listening history', () => {
    const overrides = setBookManualPlayed({}, 'audiobooks/the-odyssey', true);

    assert.deepEqual(overrides, {'audiobooks/the-odyssey': {manualPlayed: true}});
    assert.deepEqual(setBookManualPlayed(overrides, 'audiobooks/the-odyssey', false), {
        'audiobooks/the-odyssey': {manualPlayed: false},
    });
});

test('queues a manually chosen chapter and its filename-order continuation', () => {
    const [odyssey] = buildAudiobookRows(groups, {});

    assert.deepEqual(
        queueChapterContinuation(odyssey.chapters, odyssey.chapters[1]).map(chapter => chapter.title),
        ['10 — Home'],
    );
    assert.deepEqual(
        queueChapterContinuation(odyssey.chapters, odyssey.chapters[0]).map(chapter => chapter.title),
        ['02 — The Sea', '10 — Home'],
    );
});

test('play all starts at the first unfinished chapter in filename order, or the first when all are complete', () => {
    const [inProgress] = buildAudiobookRows(groups, {'odyssey-02': {manualPlayed: true}});
    assert.deepEqual(
        startPlaybackQueue(inProgress.chapters).map(chapter => chapter.title), ['10 — Home'],
    );

    const [complete] = buildAudiobookRows(groups, {
        'odyssey-02': {manualPlayed: true}, 'odyssey-10': {manualPlayed: true},
    });
    assert.deepEqual(
        startPlaybackQueue(complete.chapters).map(chapter => chapter.title),
        ['02 — The Sea', '10 — Home'],
    );
});

test('chapter rows use track tag and tag title, not filename numbering', async () => {
    const {chapterNumber, chapterDisplayTitle} = await import('../../../../web/audiobooks/discovery-utils.mjs');
    const chapter = {metadata: {normalized: {track: '3/12', title: 'The Storm'}}};
    assert.equal(chapterNumber(chapter, 0), 3);
    assert.equal(chapterNumber({metadata: {normalized: {track: null}}}, 4), 5);
    assert.equal(chapterDisplayTitle(chapter), 'The Storm');
    assert.equal(chapterDisplayTitle({metadata: {normalized: {title: '01 — Legacy'}}}), 'Legacy');
});

test('coverUrlForItem finds the audiobook group containing the item', () => {
    const sections = [
        {name: 'podcasts', groups: [{path: 'p', cover: 'c.jpg', items: [{path: 'p/1.mp3'}]}]},
        {name: 'audiobooks', groups: [
            {path: 'audiobooks/A', cover: 'cover.jpg', items: [{path: 'audiobooks/A/1.mp3'}]},
            {path: 'audiobooks/B', items: [{path: 'audiobooks/B/1.mp3'}]},
        ]},
    ];
    assert.equal(coverUrlForItem(sections, 'audiobooks/A/1.mp3'),
        `/library/cover?path=${encodeURIComponent('audiobooks/A/cover.jpg')}`);
    assert.equal(coverUrlForItem(sections, 'audiobooks/B/1.mp3'), null);
    assert.equal(coverUrlForItem(sections, 'p/1.mp3'), null);
    assert.equal(coverUrlForItem(sections, undefined), null);
    assert.equal(coverUrlForItem(undefined, 'x'), null);
});

const resumeGroups = [{
    name: 'Book', path: 'audiobooks/Book',
    items: [1, 2, 3].map(n => ({
        path: `audiobooks/Book/0${n}.mp3`, filename: `0${n}.mp3`, title: `Ch ${n}`,
        fingerprint_sha256: `fp${n}`, duration_seconds: 1000,
    })),
}];

test('audiobookResume starts a new book at chapter one', () => {
    const [book] = buildAudiobookRows(resumeGroups, {});
    const resume = audiobookResume(book);
    assert.equal(resume.mode, 'start');
    assert.equal(resume.chapter.title, 'Ch 1');
    assert.equal(resume.bookPosition, 0);
    assert.equal(resume.bookDuration, 3000);
    assert.equal(resume.queue.length, 3);
});

test('audiobookResume continues the last chapter with saved progress', () => {
    const [book] = buildAudiobookRows(resumeGroups, {
        fp1: {manualPlayed: true, furthest: 1000, resume: 1000},
        fp2: {resume: 250, furthest: 250, duration: 1000},
    });
    const resume = audiobookResume(book);
    assert.equal(resume.mode, 'continue');
    assert.equal(resume.chapter.title, 'Ch 2');
    assert.equal(resume.chapterPosition, 250);
    assert.equal(resume.chapterPercent, 25);
    assert.equal(resume.bookPosition, 1250);
    assert.equal(resume.bookPercent, 42);
    assert.deepEqual(resume.queue.map(chapter => chapter.title), ['Ch 2', 'Ch 3']);
});

test('audiobookResume restarts a completed book and handles empty books', () => {
    const [book] = buildAudiobookRows(resumeGroups, {}, {'audiobooks/Book': {manualPlayed: true}});
    const resume = audiobookResume(book);
    assert.equal(resume.mode, 'restart');
    assert.equal(resume.chapter.title, 'Ch 1');
    assert.equal(resume.bookPosition, 0);
    assert.equal(audiobookResume({chapters: []}), null);
});

test('chapterProgressPercent reports played, partial and unknown chapters', () => {
    assert.equal(chapterProgressPercent({played: true}), 100);
    assert.equal(chapterProgressPercent({resume: 50, duration_seconds: 200}), 25);
    assert.equal(chapterProgressPercent({resume: 50}), 0);
});

test('queueChapterContinuation restarts a played chapter from zero but keeps partial progress', () => {
    const chapters = [
        {path: 'a', played: true, resume: 990}, {path: 'b', played: false, resume: 40},
    ];
    assert.equal(queueChapterContinuation(chapters, chapters[0])[0].resume, 0);
    assert.equal(queueChapterContinuation(chapters, chapters[1])[0].resume, 40);
    assert.equal(queueChapterContinuation(chapters, chapters[1], {fromStart: true})[0].resume, 0);
    assert.equal(chapters[0].resume, 990);
});

test('chapterDisplayTitle strips leading numbering and punctuation only', async () => {
    const {chapterDisplayTitle} = await import('../../../../web/audiobooks/discovery-utils.mjs');
    const title = value => chapterDisplayTitle({title: value});
    assert.equal(title('14. la hora de la verdad'), 'la hora de la verdad');
    assert.equal(title('02 — The Sea'), 'The Sea');
    assert.equal(title('3) Él regresa'), 'Él regresa');
    assert.equal(title('  - ¿Qué es?'), 'Qué es?');
    assert.equal(title('1984 revisited'), '1984 revisited');
    assert.equal(title('1984'), '1984');
    assert.equal(title('...'), '...');
});

test('queueChapterContinuation restarts every played chapter that follows', () => {
    const chapters = [
        {path: 'a', played: false, resume: 5}, {path: 'b', played: true, resume: 990},
        {path: 'c', played: false, resume: 40},
    ];
    assert.deepEqual(queueChapterContinuation(chapters, chapters[0]).map(c => c.resume), [5, 0, 40]);
});

test('resetBookProgress clears chapter history and the book override only for that book', () => {
    const [book] = buildAudiobookRows(resumeGroups, {});
    const history = {fp1: {resume: 5}, fp2: {resume: 9}, other: {resume: 1}};
    const overrides = {'audiobooks/Book': {manualPlayed: true}, 'audiobooks/Other': {manualPlayed: true}};
    const reset = resetBookProgress(history, overrides, book);
    assert.deepEqual(reset.history, {other: {resume: 1}});
    assert.deepEqual(reset.overrides, {'audiobooks/Other': {manualPlayed: true}});
    assert.equal(Object.keys(history).length, 3);
});
