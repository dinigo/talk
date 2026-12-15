import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {buildAudiobookRows, filterAudiobooks, queueChapterContinuation, sortAudiobooks} from '../../../../web/audiobooks/discovery-utils.mjs';
import {startPlaybackQueue} from '../../../../web/podcasts/discovery-utils.mjs';

const source = await readFile(new URL('../../../../web/audiobooks/discovery.js', import.meta.url), 'utf8');

function setupDiscovery({groups = [], saved = {}, mobile = false} = {}) {
    const context = vm.createContext({
        LIBRARY_ACTIONS: Symbol('library-actions'),
        AudiobookCard: {},
        AudiobookChapters: {},
        formatAddedAge: () => '',
        formatDuration: () => '',
        isFresh: () => false,
        buildAudiobookRows, filterAudiobooks, queueChapterContinuation, sortAudiobooks, startPlaybackQueue,
        Vue: {
            computed: getter => ({get value() { return getter(); }}),
            inject: () => ({listeningHistory: {value: {}}, bookOverrides: {value: {}}}),
            reactive: value => value,
            ref: value => ({value}),
            onBeforeUnmount: () => {},
            watch: () => {},
        },
        window: {matchMedia: () => ({matches: mobile, addEventListener: () => {}, removeEventListener: () => {}})},
        localStorage: {getItem: () => JSON.stringify(saved)},
    });
    vm.runInContext(source.replace(/^import[\s\S]*?;\n/gm, '')
        .replace('export const AudiobookDiscovery', 'globalThis.AudiobookDiscovery'), context);
    return context.AudiobookDiscovery.setup({section: {groups}});
}

test('opening a book closes the previous book, and clicking it again closes all', () => {
    const {expandedRows, toggleExpansion} = setupDiscovery();
    toggleExpansion({path: 'audiobooks/first'});
    assert.deepEqual(Object.keys(expandedRows.value), ['audiobooks/first']);
    toggleExpansion({path: 'audiobooks/second'});
    assert.deepEqual(Object.keys(expandedRows.value), ['audiobooks/second']);
    toggleExpansion({path: 'audiobooks/second'});
    assert.deepEqual(Object.keys(expandedRows.value), []);
});

test('desktop and mobile keep newest-added order despite old sorting preferences', () => {
    const groups = [
        {path: 'old', title: 'A', created_at: '2026-10-21T12:00:00Z', items: []},
        {path: 'new', title: 'Z', created_at: '2026-10-21T13:30:00+01:00', items: []},
        {path: 'middle', title: 'B', created_at: '2026-10-21T14:15:00+02:00', items: []},
    ];
    for (const mobile of [false, true]) {
        for (const saved of [{}, {sortField: 'title', sortOrder: 1}, {sortField: 'created_at', sortOrder: 1}]) {
            const discovery = setupDiscovery({groups, saved, mobile});
            assert.deepEqual(Array.from(discovery.visibleBooks.value, book => book.path), ['new', 'middle', 'old']);
            assert.equal(discovery.isMobile.value, mobile);
            discovery.search.value = 'B';
            assert.deepEqual(Array.from(discovery.visibleBooks.value, book => book.path), ['middle']);
        }
    }
    assert.deepEqual(groups.map(book => book.path), ['old', 'new', 'middle']);
});

test('chapter clicks queue their filename-ordered continuation and play-all starts from the first unfinished', () => {
    const discovery = setupDiscovery({groups: [{
        path: 'book', title: 'Book', items: [
            {path: 'book/03.mp3', title: 'Third'},
            {path: 'book/01.mp3', title: 'First'},
            {path: 'book/02.mp3', title: 'Second'},
        ],
    }]});
    const queues = [];
    discovery.actions.playQueue = queue => queues.push(queue);
    const book = discovery.visibleBooks.value[0];
    discovery.playChapter(book, book.chapters[1]);
    discovery.playAll(book);
    assert.deepEqual(Array.from(queues[0], chapter => chapter.path), ['book/02.mp3', 'book/03.mp3']);
    assert.deepEqual(Array.from(queues[1], chapter => chapter.path), ['book/01.mp3', 'book/02.mp3', 'book/03.mp3']);
});
