import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';

const source = await readFile(new URL('../../../../web/api/client.js', import.meta.url), 'utf8');
const {startConversion, uploadConversion} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);

test('multiple voices retain selection order in JSON and multipart requests without a model', async t => {
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        requests.push({url, ...options});
        return {ok: true};
    });
    const voices = ['voice-z', 'voice-a', 'voice-m'];
    await startConversion({element: 'Article', voices});
    await uploadConversion({file: new File(['book'], 'book.epub'), voices});
    const body = JSON.parse(requests[0].body);
    assert.deepEqual(body.voices, voices);
    assert.equal(Object.hasOwn(body, 'model'), false);
    assert.deepEqual(requests[1].body.getAll('voices'), voices);
    assert.equal(requests[1].body.has('model'), false);
    assert.equal(requests[1].body.get('voice'), '');
});

test('clearing the multiselect sends the automatic voice default', async t => {
    let body;
    t.mock.method(globalThis, 'fetch', async (_url, options) => {
        body = JSON.parse(options.body);
        return {ok: true};
    });
    await startConversion({element: 'Article', model: 'm', voices: null});
    assert.equal(body.voice, '');
    assert.deepEqual(body.voices, []);
});

test('book upload sends chapter voice and intro options as multipart booleans', async t => {
    let request;
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        request = {url, ...options};
        return {ok: true};
    });
    const file = new File(['book'], 'example.epub', {type: 'application/epub+zip'});
    await uploadConversion({file, model: 'test-model', voice: 'test-voice',
        random_voice_per_chapter: true, intros: ['random']});

    assert.equal(request.url, '/convert/upload');
    assert.equal(request.method, 'POST');
    assert.equal(request.body.get('file').name, 'example.epub');
    assert.equal(request.body.get('model'), 'test-model');
    assert.equal(request.body.get('voice'), 'test-voice');
    assert.equal(request.body.get('random_voice_per_chapter'), 'true');
    assert.deepEqual(request.body.getAll('intros'), ['random']);
});

test('book upload keeps both options disabled by default and independent', async t => {
    const bodies = [];
    t.mock.method(globalThis, 'fetch', async (_url, options) => {
        bodies.push(options.body);
        return {ok: true};
    });
    const base = {file: new File(['book'], 'example.pdf'), model: 'm', voice: 'v'};
    await uploadConversion(base);
    await uploadConversion({...base, random_voice_per_chapter: true});
    await uploadConversion({...base, intros: ['a']});

    assert.deepEqual(bodies.map(body => [body.get('random_voice_per_chapter'), body.getAll('intros').length > 0]),
        [['false', false], ['true', false], ['false', true]]);
});

test('large text travels in the JSON body, never the URL', async t => {
    let request;
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        request = {url, ...options};
        return {ok: true};
    });
    const element = 'word '.repeat(100000);
    await startConversion({element, model: 'test-model', kind: 'podcast'});
    assert.equal(request.url, '/convert/start');
    assert.equal(request.method, 'POST');
    const body = JSON.parse(request.body);
    assert.equal(body.element, element);
    assert.equal(body.model, 'test-model');
    assert.equal(body.kind, 'podcast');
});
