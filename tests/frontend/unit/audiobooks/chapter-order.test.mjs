import assert from 'node:assert/strict';
import test from 'node:test';

import {
    buildAudiobookRows, queueChapterContinuation,
} from '../../../../web/audiobooks/discovery-utils.mjs';
import {startPlaybackQueue} from '../../../../web/podcasts/discovery-utils.mjs';

test('orders large books naturally by filename for display and playback', () => {
    for (const explicitFilename of [false, true]) {
        const filenames = ['131 - End.mp3', '129 - Before.mp3', '13 - Start.mp3', '130 - Next.mp3'];
        const items = filenames.map((filename, index) => ({
            ...(explicitFilename ? {filename} : {}),
            path: `audiobooks/book/${filename}`,
            title: `Label ${index}`,
            metadata: {normalized: {
                track: String(index + 1),
                album: filename.startsWith('129') ? 'Alphabetical first' : 'Other album',
            }},
        }));
        const [book] = buildAudiobookRows([{
            name: 'Book', path: 'audiobooks/book', items,
        }], {});
        const expected = [items[2].path, items[1].path, items[3].path, items[0].path];

        assert.deepEqual(book.chapters.map(chapter => chapter.path), expected);
        assert.equal(book.title, 'Alphabetical first');
        assert.deepEqual(startPlaybackQueue(book.chapters).map(chapter => chapter.path), expected);
        assert.deepEqual(queueChapterContinuation(book.chapters, book.chapters[1])
            .map(chapter => chapter.path), expected.slice(1));
        assert.deepEqual(items.map(item => item.path), filenames.map(name => `audiobooks/book/${name}`));
    }
});

test('orders all 150 chapters, including padded numbers, without track tags', () => {
    const items = Array.from({length: 150}, (_, index) => {
        const number = 150 - index;
        const filename = `${String(number).padStart(2, '0')} - Chapter.mp3`;
        return {filename, path: `audiobooks/book/${filename}`, title: `Chapter ${number}`};
    });
    const [book] = buildAudiobookRows([{name: 'Book', items}], {});
    assert.deepEqual(book.chapters.map(chapter => chapter.title),
        Array.from({length: 150}, (_, index) => `Chapter ${index + 1}`));
});
