import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {buildMediaMetadata, chapterNavigation, embeddedChapters, positionState} from '../../../../web/player/media-session.mjs';

test('metadata maps chapter, book, position and cover', () => {
    const meta = buildMediaMetadata({
        title: 'Chapter', groupName: 'Book', position: 3, cover_path: 'audiobooks/Book/cover.jpg',
        metadata: {normalized: {artist: 'Author'}},
    });
    assert.equal(meta.title, '3. Chapter');
    assert.equal(meta.album, 'Book');
    assert.equal(meta.artist, 'Author');
    assert.equal(meta.artwork[0].src, '/library/cover?path=audiobooks%2FBook%2Fcover.jpg');
});

test('metadata degrades without cover, position or artist', () => {
    assert.deepEqual(buildMediaMetadata({name: 'Ep', groupName: 'Show'}),
        {title: 'Ep', artist: 'Show', album: 'Show', artwork: []});
    assert.equal(buildMediaMetadata(null), null);
});

test('position state needs finite duration', () => {
    assert.equal(positionState({duration: NaN, currentTime: 1}), null);
    assert.deepEqual(positionState({duration: 10, currentTime: 12, playbackRate: 1.5}),
        {duration: 10, playbackRate: 1.5, position: 10});
});

test('embedded chapters describe only positions within the current file, ordered and unique', () => {
    const item = {title: 'Single file', duration_seconds: 120, metadata: {chapters: [
        {title: 'Second', startTime: 60}, {title: 'First', startTime: 0},
        {title: 'Duplicate', startTime: 60}, {title: 'Invalid', startTime: -1},
        {title: 'End', startTime: 120}, {title: 'Invalid', startTime: NaN},
    ]}};
    assert.deepEqual(buildMediaMetadata(item).chapterInfo, [
        {title: 'First', startTime: 0, artwork: []},
        {title: 'Second', startTime: 60, artwork: []},
    ]);
    assert.equal(item.metadata.chapters[0].title, 'Second', 'Metadata must not reorder library inputs');
    assert.deepEqual(chapterNavigation(item, 65), {start: 60, previous: 0, next: null});
    assert.deepEqual(chapterNavigation(item, 0), {start: 0, previous: null, next: 60});
    assert.deepEqual(embeddedChapters({metadata: {chapters: 'invalid'}}), []);
});

test('chapter metadata inherits cover and uses a readable fallback for blank titles', () => {
    const metadata = buildMediaMetadata({cover_path: 'book/cover.jpg',
        metadata: {chapters: [{title: ' ', startTime: 0}]}});
    assert.equal(metadata.chapterInfo[0].title, 'Chapter 1');
    assert.deepEqual(metadata.chapterInfo[0].artwork, metadata.artwork);
    assert.equal('chapterInfo' in buildMediaMetadata({group_size: 10}), false,
        'Sibling files must not become chapter timestamps');
});

test('native metadata and chapter navigation do not require newer Array methods', async () => {
    const source = await readFile(new URL('../../../../web/player/media-session.mjs', import.meta.url), 'utf8');
    const result = vm.runInNewContext(`${source.replace(/^export /gm, '')}
        Array.prototype.toSorted = undefined;
        Array.prototype.findLastIndex = undefined;
        const item = {title: 'Chapter', metadata: {normalized: {artist: 'Author'}, chapters: [
            {title: 'Start', startTime: 0}, {title: 'Next', startTime: 30},
        ]}};
        JSON.stringify({metadata: buildMediaMetadata(item), navigation: chapterNavigation(item, 35)});
    `);
    const {metadata, navigation} = JSON.parse(result);
    assert.equal(metadata.title, 'Chapter');
    assert.equal(metadata.artist, 'Author');
    assert.deepEqual(navigation, {start: 30, previous: 0, next: null});
});
