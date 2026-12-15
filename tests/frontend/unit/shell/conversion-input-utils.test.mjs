import assert from 'node:assert/strict';
import test from 'node:test';
import {setImmediate} from 'node:timers/promises';
import {splitConversionInputs, enqueueConversionInputs} from '../../../../web/shell/conversion-input-utils.mjs';

test('blank conversion input produces no elements', () => {
    for (const input of ['', '   ', '\t\r\n \n\r\t']) {
        assert.deepEqual(splitConversionInputs(input), []);
    }
});

test('a single URL is trimmed and kept as one element', () => {
    assert.deepEqual(splitConversionInputs(' \thttps://example.com/article \n'),
        ['https://example.com/article']);
});

test('URL batches ignore blank lines and trim each URL', () => {
    assert.deepEqual(splitConversionInputs('\n https://example.com/one \n\n\t \n\thttp://example.com/two\t\n'),
        ['https://example.com/one', 'http://example.com/two']);
});

test('URL batches support CRLF and CR separators', () => {
    assert.deepEqual(splitConversionInputs(' https://example.com/one\r\n \r\nhttps://example.com/two\r\t\rhttp://example.com/three '),
        ['https://example.com/one', 'https://example.com/two', 'http://example.com/three']);
});

test('URL batches preserve duplicates and their original order', () => {
    assert.deepEqual(splitConversionInputs('https://example.com/two\nhttps://example.com/one\nhttps://example.com/two'),
        ['https://example.com/two', 'https://example.com/one', 'https://example.com/two']);
});

test('URL recognition accepts uppercase HTTP and HTTPS without rewriting them', () => {
    assert.deepEqual(splitConversionInputs('HTTP://example.com/one\nHTTPS://example.com/two'),
        ['HTTP://example.com/one', 'HTTPS://example.com/two']);
});

test('multiline prose stays one trimmed input with internal whitespace untouched', () => {
    assert.deepEqual(splitConversionInputs(' \tFirst paragraph.\r\n\r\n  Second paragraph.\rThird paragraph. \n'),
        ['First paragraph.\r\n\r\n  Second paragraph.\rThird paragraph.']);
});

test('mixed URLs and prose stay one trimmed input without losing line breaks', () => {
    assert.deepEqual(splitConversionInputs(' \nhttps://example.com/one\n\n  Read this article.\r\nhttp://example.com/two \t'),
        ['https://example.com/one\n\n  Read this article.\r\nhttp://example.com/two']);
});

test('a URL followed by prose on the same line is not a batch', () => {
    assert.deepEqual(splitConversionInputs(' https://example.com/one extra words\nhttps://example.com/two '),
        ['https://example.com/one extra words\nhttps://example.com/two']);
});

test('URL batches preserve query strings, encoding, and fragments', () => {
    assert.deepEqual(splitConversionInputs('https://example.com/read?q=hello%20world&next=%2Fbook#chapter-2\nhttp://example.com/?tag=a&tag=b+c'),
        ['https://example.com/read?q=hello%20world&next=%2Fbook#chapter-2', 'http://example.com/?tag=a&tag=b+c']);
});

test('blank input never calls enqueue and reports no failures', async () => {
    let calls = 0;
    const result = await enqueueConversionInputs(' \r\n\t ', async () => {
        calls += 1;
    });
    assert.equal(calls, 0);
    assert.deepEqual(result, {queuedCount: 0, failures: []});
});

test('enqueue processes URLs sequentially in input order without overlapping calls', async () => {
    const events = [];
    let active = 0;
    let maxActive = 0;
    const result = await enqueueConversionInputs('https://example.com/one\nhttps://example.com/two\nhttps://example.com/one', async element => {
        active += 1;
        maxActive = Math.max(maxActive, active);
        events.push(['start', element]);
        await setImmediate();
        events.push(['finish', element]);
        active -= 1;
    });

    assert.equal(maxActive, 1);
    assert.equal(active, 0);
    assert.deepEqual(events, [
        ['start', 'https://example.com/one'],
        ['finish', 'https://example.com/one'],
        ['start', 'https://example.com/two'],
        ['finish', 'https://example.com/two'],
        ['start', 'https://example.com/one'],
        ['finish', 'https://example.com/one'],
    ]);
    assert.deepEqual(result, {queuedCount: 3, failures: []});
});

test('enqueue passes mixed prose and URLs as one unchanged element', async () => {
    const elements = [];
    const result = await enqueueConversionInputs(' \nRead this first.\n\nhttps://example.com/article \t', async element => {
        elements.push(element);
    });
    assert.deepEqual(elements, ['Read this first.\n\nhttps://example.com/article']);
    assert.deepEqual(result, {queuedCount: 1, failures: []});
});

test('an individual failure is reported while later URLs are still queued', async () => {
    const attempts = [];
    const result = await enqueueConversionInputs('https://example.com/one\nhttps://example.com/two\nhttps://example.com/three', async element => {
        attempts.push(element);
        await setImmediate();
        if (element === 'https://example.com/two') throw new Error('Conversion unavailable');
    });
    assert.deepEqual(attempts, ['https://example.com/one', 'https://example.com/two', 'https://example.com/three']);
    assert.deepEqual(result, {
        queuedCount: 2,
        failures: [{element: 'https://example.com/two', error: 'Conversion unavailable'}],
    });
});

test('all failed URLs produce zero queued items and failures in input order', async () => {
    const result = await enqueueConversionInputs('https://example.com/one\nhttps://example.com/two', async element => {
        await setImmediate();
        throw new Error(`Cannot queue ${element}`);
    });
    assert.deepEqual(result, {
        queuedCount: 0,
        failures: [
            {element: 'https://example.com/one', error: 'Cannot queue https://example.com/one'},
            {element: 'https://example.com/two', error: 'Cannot queue https://example.com/two'},
        ],
    });
});

test('enqueue stringifies non-Error failures and catches synchronous throws', async () => {
    const errors = ['Service offline', 503, null, {message: 'Not an Error instance'}];
    let index = 0;
    const result = await enqueueConversionInputs('https://example.com/one\nhttps://example.com/two\nhttps://example.com/three\nhttps://example.com/four', () => {
        throw errors[index++];
    });
    assert.deepEqual(result, {
        queuedCount: 0,
        failures: [
            {element: 'https://example.com/one', error: 'Service offline'},
            {element: 'https://example.com/two', error: '503'},
            {element: 'https://example.com/three', error: 'null'},
            {element: 'https://example.com/four', error: '[object Object]'},
        ],
    });
});
