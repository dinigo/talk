import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import {buildPlayerBreadcrumbModel, measureLabelOverflow} from '../../../../web/player/breadcrumb-utils.mjs';

function stubGlobal(t, key, value) {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, {configurable: true, writable: true, value});
    t.after(() => {
        if (descriptor) Object.defineProperty(globalThis, key, descriptor);
        else delete globalThis[key];
    });
}

test('breadcrumb prefers metadata chapter title and retains the book display title', () => {
    assert.deepEqual(buildPlayerBreadcrumbModel({
        groupName: '  Book album  ', title: ' Chapter title ', name: '001.mp3',
    }), [{label: 'Book album'}, {label: 'Chapter title'}]);
});

test('breadcrumb omits blanks and duplicate labels without adding navigation fields', () => {
    assert.deepEqual(buildPlayerBreadcrumbModel(null), []);
    assert.deepEqual(buildPlayerBreadcrumbModel({}), []);
    assert.deepEqual(buildPlayerBreadcrumbModel({groupName: ' ', title: ' ', name: 'Episode'}),
        [{label: 'Episode'}]);
    assert.deepEqual(buildPlayerBreadcrumbModel({groupName: ' Book ', title: 'Book'}),
        [{label: 'Book'}]);
    assert.deepEqual(buildPlayerBreadcrumbModel({groupName: 'Book', title: null, name: 'Chapter'}),
        [{label: 'Book'}, {label: 'Chapter'}]);
    assert.deepEqual(buildPlayerBreadcrumbModel({groupName: 'Book', title: {}, name: 42}),
        [{label: 'Book'}]);
});

test('overflow measurement animates only genuine, measurable overflow', () => {
    assert.equal(measureLabelOverflow(100, 175), 75);
    assert.equal(measureLabelOverflow(100, 80), 0);
    assert.equal(measureLabelOverflow(100, 100), 0);
    assert.equal(measureLabelOverflow(100, 101), 0);
    assert.equal(measureLabelOverflow(0, 100), 0);
    assert.equal(measureLabelOverflow(undefined, 100), 0);
    assert.equal(measureLabelOverflow(100, Infinity), 0);
});

let componentInstance = 0;

async function loadComponent(t) {
    let mounted;
    let unmount;
    let labelChanged;
    stubGlobal(t, 'Vue', {
        ref: value => ({value}),
        computed: getter => ({get value() { return getter(); }}),
        nextTick: async () => {},
        onMounted: callback => { mounted = callback; },
        onBeforeUnmount: callback => { unmount = callback; },
        watch: (_getter, callback) => { labelChanged = callback; },
    });
    const helperUrl = new URL('../../../../web/player/breadcrumb-utils.mjs', import.meta.url).href;
    const source = (await readFile(new URL('../../../../web/player/breadcrumb.js', import.meta.url), 'utf8'))
        .replace('./breadcrumb-utils.mjs', helperUrl);
    const component = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}#${componentInstance++}`);
    return {component, mount: () => mounted(), unmount: () => unmount(),
        labelChanged: () => labelChanged()};
}

test('overflow label responds to size/title changes and disconnects on unmount', async t => {
    const observed = [];
    let resize;
    let disconnected = false;
    stubGlobal(t, 'ResizeObserver', class {
        constructor(callback) { resize = callback; }
        observe(element) { observed.push(element); }
        disconnect() { disconnected = true; }
    });
    stubGlobal(t, 'window', {removeEventListener() {}});
    const harness = await loadComponent(t);
    const state = harness.component.OverflowLabel.setup({label: 'Long title'});
    state.viewport.value = {clientWidth: 100};
    state.text.value = {scrollWidth: 175};
    harness.mount();
    assert.deepEqual(observed, [state.viewport.value, state.text.value]);
    assert.equal(state.overflowing.value, true);
    assert.deepEqual(state.marqueeStyle.value, {'--marquee-distance': '-75px'});
    state.viewport.value.clientWidth = 200;
    resize();
    assert.equal(state.overflowing.value, false);
    state.text.value.scrollWidth = 280;
    await harness.labelChanged();
    assert.equal(state.marqueeStyle.value['--marquee-distance'], '-80px');
    harness.unmount();
    assert.equal(disconnected, true);
    state.text.value.scrollWidth = 600;
    resize();
    assert.equal(state.marqueeStyle.value['--marquee-distance'], '-80px');
});

test('overflow label falls back to resize events and removes the listener', async t => {
    let listener;
    let removed;
    stubGlobal(t, 'ResizeObserver', undefined);
    stubGlobal(t, 'window', {
        addEventListener: (event, callback) => { assert.equal(event, 'resize'); listener = callback; },
        removeEventListener: (event, callback) => { assert.equal(event, 'resize'); removed = callback; },
    });
    const harness = await loadComponent(t);
    const state = harness.component.OverflowLabel.setup({label: 'Short title'});
    state.viewport.value = {clientWidth: 100};
    state.text.value = {scrollWidth: 40};
    harness.mount();
    assert.equal(state.overflowing.value, false);
    state.text.value.scrollWidth = 140;
    listener();
    assert.equal(state.overflowing.value, true);
    harness.unmount();
    assert.equal(removed, listener);
});

test('breadcrumb model follows current item changes', async t => {
    const harness = await loadComponent(t);
    const props = {current: null};
    const state = harness.component.PlayerBreadcrumb.setup(props);
    assert.deepEqual(state.model.value, []);
    props.current = {groupName: 'Book', title: 'Chapter one'};
    assert.deepEqual(state.model.value, [{label: 'Book'}, {label: 'Chapter one'}]);
    props.current = {groupName: 'Book', title: 'Chapter two'};
    assert.deepEqual(state.model.value, [{label: 'Book'}, {label: 'Chapter two'}]);
});
