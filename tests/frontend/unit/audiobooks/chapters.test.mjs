import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import {buildAudiobookRows, chapterProgressPercent} from '../../../../web/audiobooks/discovery-utils.mjs';

const source = await readFile(new URL('../../../../web/audiobooks/chapters.js', import.meta.url), 'utf8');

function setup(current = null) {
    const actions = {current: {value: current}};
    const context = vm.createContext({
        Vue: {inject: () => actions},
        LIBRARY_ACTIONS: Symbol('library-actions'),
        chapterProgressPercent,
        formatDuration: () => '',
    });
    vm.runInContext(source.replace(/^import .*;\n/gm, '')
        .replace('export const AudiobookChapters', 'globalThis.AudiobookChapters'), context);
    return {...context.AudiobookChapters.setup(), actions};
}

test('short playing chapters show actual progress despite the played threshold', () => {
    const [book] = buildAudiobookRows([{
        name: 'Book', path: 'book', items: [{
            path: 'book/01.mp3', fingerprint_sha256: 'one', duration_seconds: 120,
        }],
    }], {one: {resume: 30, furthest: 30, duration: 120}});
    const chapter = book.chapters[0];
    const view = setup(chapter);
    assert.equal(chapter.played, true, 'Existing completion policy remains independent from position');
    assert.equal(view.inProgress(chapter), true);
    assert.equal(view.chapterProgressPercent(chapter), 25);
});

test('active chapters show progress from zero and below one percent, including replay', () => {
    const chapter = {path: 'book/01.mp3', resume: 0, duration_seconds: 3600, played: true};
    const view = setup(chapter);
    assert.equal(view.inProgress(chapter), true);
    assert.equal(view.chapterProgressPercent(chapter), 0);
    chapter.resume = 1;
    assert.equal(view.inProgress(chapter), true);
    assert.ok(view.chapterProgressPercent(chapter) < 1);
    view.actions.current.value = null;
    assert.equal(view.inProgress(chapter), true, 'Early partial progress survives navigation and pause');
    chapter.resume = 3600;
    assert.equal(view.inProgress(chapter), false, 'Completed inactive chapters need no partial bar');
    chapter.resume = 0;
    assert.equal(view.inProgress(chapter), false, 'Untouched inactive chapters need no bar');
});

test('chapter progress uses duration measured by playback when metadata duration is missing', () => {
    const chapter = {path: 'book/01.mp3', resume: 30, duration: 120, duration_seconds: null};
    const view = setup(chapter);
    assert.equal(view.inProgress(chapter), true);
    assert.equal(view.chapterProgressPercent(chapter), 25);
});
