import assert from 'node:assert/strict';
import test from 'node:test';
import {fillInputFromClipboard} from '../../../../web/shell/clipboard-input-utils.mjs';

function inputState(element = '') {
    return {
        element,
        canFill() { return !this.element.trim(); },
        setInput(text) { this.element = text; },
    };
}

async function fill(state, clipboard) {
    await fillInputFromClipboard(clipboard, () => state.canFill(), text => state.setInput(text));
}

test('clipboard fills single URLs and URL batches, retaining line breaks', async () => {
    for (const text of ['https://example.com/one', 'https://example.com/one\n\nhttps://example.com/two']) {
        const state = inputState();
        await fill(state, {readText: async () => `  ${text}  `});
        assert.equal(state.element, text);
    }
});

test('clipboard ignores empty content, prose, mixed text, and non-HTTP URLs', async () => {
    for (const text of ['', '  \n ', 'Some text', 'https://example.com\nSome text', 'file:///book.epub']) {
        const state = inputState();
        await fill(state, {readText: async () => text});
        assert.equal(state.element, '');
    }
});

test('clipboard never reads or replaces an existing input', async () => {
    const state = inputState('User draft');
    await fill(state, {readText: () => assert.fail('must not read clipboard')});
    assert.equal(state.element, 'User draft');
});

test('clipboard never replaces text entered while its read is pending', async () => {
    const state = inputState();
    let resolveRead;
    const pending = fill(state, {readText: () => new Promise(resolve => { resolveRead = resolve; })});
    state.element = 'New user draft';
    resolveRead('https://example.com');
    await pending;
    assert.equal(state.element, 'New user draft');
});

test('clipboard rechecks eligibility if the dialog closes or files are selected', async () => {
    const state = inputState();
    let eligible = true;
    state.canFill = () => eligible;
    let resolveRead;
    const pending = fill(state, {readText: () => new Promise(resolve => { resolveRead = resolve; })});
    eligible = false;
    resolveRead('https://example.com');
    await pending;
    assert.equal(state.element, '');
});

test('unavailable, rejected, and throwing clipboard APIs are harmless', async () => {
    for (const clipboard of [undefined, {},
        {readText: async () => { throw new Error('Permission denied'); }},
        {readText: () => { throw new Error('Unavailable'); }},
    ]) {
        const state = inputState();
        await fill(state, clipboard);
        assert.equal(state.element, '');
    }
});
