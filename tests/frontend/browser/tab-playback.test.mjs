import assert from 'node:assert/strict';
import {execFileSync, spawn} from 'node:child_process';
import {once} from 'node:events';
import {existsSync} from 'node:fs';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import test from 'node:test';
import {fileURLToPath} from 'node:url';

// Opt-in real-browser regression: RUN_BROWSER_TESTS=1 node --test 'tests/frontend/browser/*.test.mjs'
// TAB_PLAYBACK_BASELINE serves the requested web paths exactly as recorded at that Git ref.
const browser = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const root = fileURLToPath(new URL('../../../web/', import.meta.url));
const enabled = process.env.RUN_BROWSER_TESTS === '1';

function wav() {
    const samples = 120 * 8000;
    const data = Buffer.alloc(44 + samples * 2);
    data.write('RIFF', 0);
    data.writeUInt32LE(data.length - 8, 4);
    data.write('WAVEfmt ', 8);
    data.writeUInt32LE(16, 16);
    data.writeUInt16LE(1, 20);
    data.writeUInt16LE(1, 22);
    data.writeUInt32LE(8000, 24);
    data.writeUInt32LE(16000, 28);
    data.writeUInt16LE(2, 32);
    data.writeUInt16LE(16, 34);
    data.write('data', 36);
    data.writeUInt32LE(samples * 2, 40);
    for (let i = 0; i < samples; i++) data.writeInt16LE(Math.sin(i * Math.PI / 20) * 1000, 44 + i * 2);
    return data;
}

async function connect(url) {
    const socket = new WebSocket(url);
    await once(socket, 'open');
    let sequence = 0;
    const pending = new Map();
    const errors = [];
    socket.addEventListener('message', event => {
        const message = JSON.parse(event.data);
        if (message.method === 'Runtime.exceptionThrown') {
            errors.push(message.params.exceptionDetails.exception?.description
                || message.params.exceptionDetails.text);
        }
        if (!message.id) return;
        const request = pending.get(message.id);
        pending.delete(message.id);
        if (message.error) request.reject(new Error(message.error.message));
        else request.resolve(message.result);
    });
    const send = (method, params = {}) => new Promise((resolve, reject) => {
        const id = ++sequence;
        pending.set(id, {resolve, reject});
        socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async expression => {
        const result = await send('Runtime.evaluate', {
            expression, awaitPromise: true, returnByValue: true,
        });
        if (result.exceptionDetails) {
            throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
        }
        return result.result.value;
    };
    return {socket, send, evaluate, errors};
}

test('real Vue/PrimeVue tabs preserve the playing audio node, position and paused state', {
    skip: !enabled && 'Set RUN_BROWSER_TESTS=1 to run Chrome against the pinned CDN runtimes',
    timeout: 90000,
}, async t => {
    assert.ok(existsSync(browser), `Chrome not found: set CHROME_BIN (currently ${browser})`);
    const profile = await mkdtemp(fileURLToPath(new URL('./.tab-playback-browser-', import.meta.url)));
    let chrome;
    t.after(async () => {
        if (chrome?.pid && chrome.exitCode === null && chrome.signalCode === null) {
            const exited = once(chrome, 'exit');
            chrome.kill();
            await exited;
        }
        await rm(profile, {recursive: true, force: true, maxRetries: 10, retryDelay: 100});
    });
    const item = {
        path: 'podcasts/test/episode.wav', filename: 'episode.wav', name: 'Playback fixture',
        title: 'Playback fixture', duration_seconds: 120, fingerprint_sha256: 'tab-playback-fixture',
        created_at: new Date().toISOString(), cover_path: 'podcasts/test/cover.svg',
        metadata: {warnings: [], normalized: {artist: 'Fixture host'}},
    };
    const chapter = {...item, path: 'audiobooks/book/chapter.wav', title: 'Test chapter',
        fingerprint_sha256: 'tab-playback-book', position: 1, cover_path: 'audiobooks/book/cover.svg',
        metadata: {warnings: [], normalized: {artist: 'Fixture author'}}};
    const secondChapter = {...chapter, path: 'audiobooks/book/second.wav',
        filename: 'second.wav', title: 'Second chapter', position: 2,
        fingerprint_sha256: 'tab-playback-book-second'};
    const dashboard = {jobs: [], library: {sections: [
        {name: 'podcasts', groups: [{name: 'Test podcast', path: 'podcasts/test', items: [item]}]},
        {name: 'audiobooks', groups: [{name: 'Test book', title: 'Test book', path: 'audiobooks/book',
            cover: 'cover.svg', created_at: new Date().toISOString(), items: [chapter, secondChapter]}]},
    ]}};
    const audio = wav();
    let holdDashboard = false;
    let holdConfig = false;
    const heldDashboardResponses = new Set();
    const server = http.createServer(async (request, response) => {
        const url = new URL(request.url, 'http://localhost');
        if (url.pathname === '/dashboard' && holdDashboard) {
            heldDashboardResponses.add(response);
            response.once('close', () => heldDashboardResponses.delete(response));
            return;
        }
        if (url.pathname === '/config' && holdConfig) return;
        const payload = url.pathname === '/dashboard' ? dashboard
            : url.pathname === '/config' ? {models: {}, voices: {}, clips: {}}
                : url.pathname === '/public-url' ? {url: ''} : null;
        if (payload) {
            response.setHeader('Content-Type', 'application/json');
            response.end(JSON.stringify(payload));
            return;
        }
        if (url.pathname === '/library/cover') {
            response.setHeader('Content-Type', 'image/svg+xml');
            response.end('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="blue"/></svg>');
            return;
        }
        if (url.pathname === '/library/download') {
            const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || '');
            const start = range ? Number(range[1]) : 0;
            const end = range?.[2] ? Number(range[2]) : audio.length - 1;
            response.writeHead(range ? 206 : 200, {
                'Content-Type': 'audio/wav', 'Accept-Ranges': 'bytes',
                'Content-Length': end - start + 1,
                ...(range ? {'Content-Range': `bytes ${start}-${end}/${audio.length}`} : {}),
            });
            response.end(audio.subarray(start, end + 1));
            return;
        }
        try {
            const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
            assert.ok(!name.includes('..'));
            if (name === 'favicon.ico') {
                response.writeHead(204).end();
                return;
            }
            response.setHeader('Content-Type', name.endsWith('.html') ? 'text/html'
                : name.endsWith('.css') ? 'text/css' : 'text/javascript');
            response.end(process.env.TAB_PLAYBACK_BASELINE
                ? execFileSync('git', ['show', `${process.env.TAB_PLAYBACK_BASELINE}:web/${name}`], {cwd: root})
                : await readFile(path.join(root, name)));
        } catch {
            response.writeHead(404).end();
        }
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(() => new Promise(resolve => {
        server.closeAllConnections();
        server.close(resolve);
    }));
    chrome = spawn(browser, [
        '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
        '--no-first-run', '--no-default-browser-check', '--autoplay-policy=no-user-gesture-required',
        '--ignore-certificate-errors', '--mute-audio', 'about:blank',
    ], {stdio: ['ignore', 'ignore', 'pipe']});
    const endpoint = await new Promise((resolve, reject) => {
        let output = '';
        chrome.stderr.on('data', chunk => {
            output += chunk;
            const found = /DevTools listening on (ws:\/\/[^\s]+)/.exec(output);
            if (found) resolve(found[1]);
        });
        chrome.once('error', reject);
        chrome.once('exit', code => reject(new Error(`Chrome exited ${code}: ${output}`)));
    });
    const port = new URL(endpoint).port;
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const cdp = await connect(targets.find(target => target.type === 'page').webSocketDebuggerUrl);
    t.after(() => cdp.socket.close());
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
        window.nativeMediaActions = {};
        const setActionHandler = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
        navigator.mediaSession.setActionHandler = (action, handler) => {
            nativeMediaActions[action] = handler;
            return setActionHandler(action, handler);
        };
    `});
    const evaluate = cdp.evaluate;
    const waitFor = async (expression, timeout = 20000) => {
        const deadline = Date.now() + timeout;
        while (Date.now() < deadline) {
            if (await evaluate(expression)) return;
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        const state = await evaluate(`(() => {
            const audio = document.querySelector('audio');
            return audio && {src: audio.currentSrc, paused: audio.paused,
                ended: audio.ended, time: audio.currentTime,
                same: audio === window.originalAudio};
        })()`);
        assert.fail(`Browser condition timed out: ${expression}; playback: ${JSON.stringify(state)}; errors: ${cdp.errors.join('\n')}`);
    };
    await cdp.send('Page.navigate', {url: `http://127.0.0.1:${server.address().port}/`});
    await waitFor(`!!document.querySelector('.podcast-title')`);
    await evaluate(`(() => {
        const state = document.querySelector('#app')._vnode.component.setupState;
        window.headerFixture = {sections: state.sections, queued: state.queued};
        state.sections = state.sections.map(section => ({
            ...section,
            groups: section.name === 'audiobooks'
                ? Array.from({length: 100}, (_, index) => ({
                    ...section.groups[0], path: 'audiobooks/layout-' + index,
                }))
                : [{...section.groups[0], items: Array.from({length: 100}, (_, index) => ({
                    ...section.groups[0].items[0], path: 'podcasts/layout-' + index,
                }))}],
        }));
        state.queued = Array.from({length: 100}, (_, index) => ({job_id: 'layout-' + index}));
    })()`);
    await waitFor(`['podcast-count', 'book-count', 'job-count']
        .every(id => document.getElementById(id)?.textContent === '100')`);
    await evaluate(`document.fonts.ready`);
    for (const width of [320, 375, 640, 768, 1280]) {
        await cdp.send('Emulation.setDeviceMetricsOverride', {
            width, height: 800, deviceScaleFactor: 1, mobile: width <= 640,
        });
        const navigation = await evaluate(`(() => {
            const content = document.querySelector('.p-tablist-content');
            const bounds = content.getBoundingClientRect();
            return {
                horizontalOverflow: content.scrollWidth - content.clientWidth,
                verticalOverflow: content.scrollHeight - content.clientHeight,
                overflowX: getComputedStyle(content).overflowX,
                overflowY: getComputedStyle(content).overflowY,
                visible: [...document.querySelectorAll('.app-navigation .tab-label, .tab-count > .p-badge:not([hidden])')]
                    .every(node => {
                        const box = node.getBoundingClientRect();
                        return box.left >= bounds.left && box.right <= bounds.right
                            && box.top >= bounds.top && box.bottom <= bounds.bottom;
                    }),
            };
        })()`);
        assert.ok(navigation.horizontalOverflow <= 0 && navigation.verticalOverflow <= 0
            && navigation.visible, `Tabs fit without scrollbars or clipped labels/badges at ${width}px: ${JSON.stringify(navigation)}`);
    }
    await evaluate(`Object.assign(document.querySelector('#app')._vnode.component.setupState, headerFixture)`);
    await waitFor(`document.querySelectorAll('.podcast-title').length === 1`);
    for (const width of [375, 1280]) {
        await cdp.send('Emulation.setDeviceMetricsOverride', {
            width, height: 800, deviceScaleFactor: 1, mobile: width < 640,
        });
        for (const view of ['Podcasts', 'Books']) {
            await evaluate(`document.querySelector('[role="tab"][aria-label="${view}"]').click()`);
            await waitFor(`!!document.querySelector('#${view === 'Books' ? 'audiobooks' : 'podcasts'} .p-iconfield')`);
            const layout = await evaluate(`(() => {
                const section = document.querySelector('#${view === 'Books' ? 'audiobooks' : 'podcasts'}');
                const input = section.querySelector('input[type="search"]');
                const icon = section.querySelector('.p-inputicon');
                const filters = section.querySelector('[class$="-filters"]');
                const fab = document.querySelector('.add-content-fab');
                const style = getComputedStyle(input);
                const inputBox = input.getBoundingClientRect();
                const iconBox = icon.getBoundingClientRect();
                return {
                    inputStyled: style.borderTopStyle === 'solid' && parseFloat(style.borderTopWidth) > 0,
                    iconInside: iconBox.left >= inputBox.left && iconBox.right <= inputBox.right,
                    textClearsIcon: inputBox.left + parseFloat(style.paddingLeft) >= iconBox.right,
                    filtersFit: filters.scrollWidth <= filters.clientWidth + 1,
                    nativeFab: fab.classList.contains('p-button-warn'),
                    fabSize: [fab.getBoundingClientRect().width, fab.getBoundingClientRect().height],
                    fabDistinct: getComputedStyle(fab).backgroundColor !== getComputedStyle(
                        document.querySelector('.podcast-discovery-heading .p-button')).backgroundColor,
                };
            })()`);
            assert.deepEqual(layout, {
                inputStyled: true, iconInside: true, textClearsIcon: true, filtersFit: true,
                nativeFab: true, fabSize: [56, 56], fabDistinct: true,
            }, `${view} at ${width}px retains native controls and responsive layout`);
        }
        await evaluate(`document.querySelector('.add-content-fab').click()`);
        await waitFor(`!!document.querySelector('[role="dialog"]')`);
        assert.equal(await evaluate(`(() => {
            const box = document.querySelector('[role="dialog"]').getBoundingClientRect();
            return box.left >= 0 && box.right <= innerWidth && box.width > 0;
        })()`), true, `Add dialog fits ${width}px viewport`);
        await evaluate(`document.querySelector('.p-dialog-close-button').click()`);
        await waitFor(`!document.querySelector('[role="dialog"]')`);
    }
    await evaluate(`document.querySelector('[role="tab"][aria-label="Podcasts"]').click()`);
    await waitFor(`location.hash === '#podcasts'`);
    const transitions = [
        ['Books tab', `document.querySelector('[role="tab"][aria-label="Books"]').click()`, 'audiobooks'],
        ['Jobs tab', `document.querySelector('[role="tab"][aria-label="Jobs"]').click()`, 'jobs'],
        ['Podcasts tab', `document.querySelector('[role="tab"][aria-label="Podcasts"]').click()`, 'podcasts'],
        ['hash navigation', `location.hash = 'audiobooks'`, 'audiobooks'],
        ['browser Back', `history.back()`, 'podcasts'],
        ['browser Forward', `history.forward()`, 'audiobooks'],
    ];
    await evaluate(`window.originalAudio = document.querySelector('audio');
        window.navigationPauses = 0;
        originalAudio.addEventListener('pause', () => { navigationPauses++; })`);
    for (const kind of ['podcast', 'book']) {
        if (kind === 'podcast') {
            await evaluate(`document.querySelector('.podcast-title').click()`);
        } else {
            await evaluate(`document.querySelector('[aria-label="Play all chapters"]').click()`);
            await waitFor(`!!document.querySelector('#playerCover img')`);
        }
        await waitFor(`!originalAudio.paused && originalAudio.currentTime > 0`);
        assert.deepEqual(await evaluate(`(() => {
            const metadata = navigator.mediaSession.metadata;
            return {title: metadata?.title, artist: metadata?.artist, album: metadata?.album,
                cover: metadata?.artwork[0] && new URL(metadata.artwork[0].src).searchParams.get('path')};
        })()`), kind === 'book'
            ? {title: '1. Test chapter', artist: 'Fixture author', album: 'Test book',
                cover: chapter.cover_path}
            : {title: 'Playback fixture', artist: 'Fixture host', album: 'Test podcast',
                cover: item.cover_path}, `${kind}: native metadata matches the active item`);
        for (const width of [375, 1280]) {
            await cdp.send('Emulation.setDeviceMetricsOverride', {
                width, height: 800, deviceScaleFactor: 1, mobile: width < 640,
            });
            const layout = await evaluate(`({
                rows: document.querySelectorAll('#playerBar .player-row').length,
                height: document.querySelector('#playerBar').getBoundingClientRect().height,
            })`);
            assert.equal(layout.rows, 2, 'Player keeps the original title and audio rows only');
            assert.ok(layout.height <= 140, `Compact player height: ${layout.height}px at ${width}px`);
        }
        await evaluate(`originalAudio.currentTime = 12`);
        await waitFor(`originalAudio.currentTime >= 12 && !originalAudio.seeking`);
        await evaluate(`navigationPauses = 0`);
        for (const [label, action, view] of transitions) {
            const before = await evaluate(`originalAudio.currentTime`);
            await evaluate(action);
            await waitFor(`location.hash === '#${view}'`);
            await waitFor(`(() => {
                const tab = document.querySelector('[role="tab"][aria-selected="true"]');
                const panel = document.getElementById(tab.getAttribute('aria-controls'));
                return panel && getComputedStyle(panel).display !== 'none'
                    && panel.getAttribute('aria-labelledby') === tab.id;
            })()`);
            await new Promise(resolve => setTimeout(resolve, 100));
            const state = await evaluate(`({
                same: originalAudio === document.querySelector('audio'),
                connected: originalAudio.isConnected, paused: originalAudio.paused,
                time: originalAudio.currentTime,
                refSame: document.querySelector('#app')._vnode.component.refs.playerEl === originalAudio,
            })`);
            assert.deepEqual({same: state.same, connected: state.connected, paused: state.paused, refSame: state.refSame},
                {same: true, connected: true, paused: false, refSame: true}, `${kind} ${label}: ${JSON.stringify(state)}`);
            assert.ok(state.time >= before, `${kind} ${label}: playback position reset ${before} -> ${state.time}`);
            await waitFor(`originalAudio.currentTime > ${state.time + 0.05}`);
        }
        await evaluate(`document.querySelector('.add-content-fab').click()`);
        await waitFor(`!!document.querySelector('[role="dialog"]')`);
        await evaluate(`document.querySelector('.p-dialog-close-button').click()`);
        await waitFor(`!document.querySelector('[role="dialog"]')`);
        assert.equal(await evaluate(`originalAudio.paused`), false, 'Opening Add must not pause audio');
        for (const width of [375, 1280]) {
            await cdp.send('Emulation.setDeviceMetricsOverride', {
                width, height: 800, deviceScaleFactor: 1, mobile: width < 640,
            });
            await new Promise(resolve => setTimeout(resolve, 100));
            assert.equal(await evaluate(`originalAudio === document.querySelector('audio') && !originalAudio.paused`),
                true, `${kind}: responsive layout changes preserve audio`);
        }
        assert.equal(await evaluate(`navigationPauses`), 0, `${kind}: navigation must not interrupt playback`);
    }
    await evaluate(`originalAudio.pause()`);
    const pausedTime = await evaluate(`originalAudio.currentTime`);
    for (const [, action, view] of transitions) {
        await evaluate(action);
        await waitFor(`location.hash === '#${view}'`);
        await new Promise(resolve => setTimeout(resolve, 100));
        assert.deepEqual(await evaluate(`({
            same: originalAudio === document.querySelector('audio'),
            paused: originalAudio.paused, time: originalAudio.currentTime,
        })`), {same: true, paused: true, time: pausedTime});
    }
    await evaluate(`originalAudio.currentTime = 37`);
    await waitFor(`!originalAudio.seeking && originalAudio.currentTime === 37`);
    await cdp.send('Page.reload');
    await waitFor(`document.querySelector('audio')?.readyState >= 1`);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`), {paused: true, time: 37, visible: true}, 'Real reload restores saved playback');
    await evaluate(`document.querySelector('audio').play()`);
    await waitFor(`document.querySelector('audio').currentTime >= 38`);
    await cdp.send('Page.reload');
    await waitFor(`document.querySelector('audio')?.readyState >= 1`);
    const playingReload = await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`);
    assert.equal(playingReload.paused, true, 'Reload must not autoplay');
    assert.equal(playingReload.visible, true, 'Reload keeps player visible');
    assert.ok(playingReload.time >= 38 && playingReload.time < 40,
        `Reload while playing preserves latest position, got ${playingReload.time}`);
    await evaluate(`window.originalAudio = document.querySelector('audio')`);
    // A poll can discover the next episode before a tab/background transition.
    // Advancing must use that snapshot, not wait for another network request.
    await evaluate(`document.querySelector('[role="tab"][aria-label="Podcasts"]').click()`);
    await waitFor(`location.hash === '#podcasts'`);
    await evaluate(`document.querySelector('.podcast-title').click()`);
    await waitFor(`!originalAudio.paused && !originalAudio.seeking && originalAudio.currentTime > 0`);
    const next = {...item, path: 'podcasts/test/next.wav', filename: 'next.wav',
        name: 'Next fixture', title: 'Next fixture', fingerprint_sha256: 'next-fixture'};
    dashboard.library.sections[0].groups[0].items.push(next);
    await waitFor(`document.querySelectorAll('.podcast-title').length === 2`);
    holdDashboard = true;
    await evaluate(`document.querySelector('[role="tab"][aria-label="Books"]').click(); originalAudio.currentTime = originalAudio.duration - 0.1`);
    await waitFor(`originalAudio.currentSrc.includes('next.wav') && !originalAudio.paused && originalAudio.currentTime > 0`, 3000);
    assert.equal(await evaluate(`originalAudio === document.querySelector('audio')`), true);
    holdDashboard = false;
    for (const [label, history, expected] of [
        ['snapshot fallback', {}, 37],
        ['history zero', {[item.fingerprint_sha256]: {resume: 0}}, 0],
        ['newer history', {[item.fingerprint_sha256]: {resume: 53}}, 53],
        ['manual queue', {[chapter.fingerprint_sha256]: {
            resume: 53, furthest: 120, duration: 120, manualPlayed: true,
        }}, 37],
    ]) {
        const script = await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
            localStorage.setItem('readify.playerState', ${JSON.stringify(JSON.stringify({
                version: 1, path: item.path, time: 37, queue: [], isPlayingQueue: false, playNext: true,
            }))});
            localStorage.setItem('readify.podcast-listening-history', ${JSON.stringify(JSON.stringify(history))});
            window.restoreFixture = ${JSON.stringify(label)};
        `});
        await cdp.send('Page.reload');
        await waitFor(`window.restoreFixture === ${JSON.stringify(label)}
            && document.querySelector('audio')?.readyState >= 1
            && JSON.parse(localStorage.getItem('readify.playerState')).fingerprint_sha256
                === ${JSON.stringify(item.fingerprint_sha256)}`);
        assert.deepEqual(await evaluate(`({
            paused: document.querySelector('audio').paused,
            time: document.querySelector('audio').currentTime,
        })`), {paused: true, time: expected}, `Reload uses ${label}`);
        await cdp.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: script.identifier});
    }
    await evaluate(`document.querySelector('[role="tab"][aria-label="Books"]').click()`);
    await waitFor(`location.hash === '#audiobooks'`);
    await waitFor(`!!document.querySelector('.audiobook-title')`);
    await evaluate(`document.querySelector('.audiobook-title').click()`);
    await waitFor(`!!document.querySelector('.chapter-table tbody tr')`);
    const immediateSelection = await evaluate(`(() => {
        document.querySelector('.chapter-table tbody tr').click();
        return JSON.parse(localStorage.getItem('readify.playerState'));
    })()`);
    assert.equal(immediateSelection.path, chapter.path, 'Selection persists before the first timeupdate');
    assert.equal(immediateSelection.time, 0, 'Manual replay stores zero rather than old chapter progress');
    await waitFor(`document.querySelector('audio').currentSrc.includes('chapter.wav')
        && !document.querySelector('audio').paused && !document.querySelector('audio').seeking
        && document.querySelector('audio').currentTime > 0`);
    assert.ok(await evaluate(`document.querySelector('audio').currentTime < 2`),
        'Manually replaying a played chapter resets to zero, not fingerprint history');
    await waitFor(`!!document.querySelector('.playing-chapter [role="progressbar"]')`);
    await evaluate(`document.querySelector('audio').pause(); document.querySelector('audio').currentTime = 30`);
    await waitFor(`!document.querySelector('audio').seeking
        && document.querySelector('.playing-chapter [role="progressbar"]')?.getAttribute('aria-valuenow') === '25'`);
    assert.equal(await evaluate(`document.querySelector('.playing-chapter [role="progressbar"]')
        .getAttribute('aria-valuenow')`), '25', 'Short played chapters keep real playback progress, not 100% or no bar');
    await evaluate(`document.querySelector('audio').play()`);
    holdDashboard = true;
    await evaluate(`document.querySelector('audio').currentTime = document.querySelector('audio').duration - 0.1`);
    await waitFor(`document.querySelector('audio').currentSrc.includes('second.wav')
        && !document.querySelector('audio').paused && document.querySelector('audio').currentTime > 0`, 3000);
    assert.deepEqual(await evaluate(`(() => {
        const metadata = navigator.mediaSession.metadata;
        return {title: metadata?.title, artist: metadata?.artist,
            cover: metadata?.artwork[0] && new URL(metadata.artwork[0].src).searchParams.get('path')};
    })()`), {title: '2. Second chapter', artist: 'Fixture author', cover: chapter.cover_path},
    'Automatic advance publishes the next chapter metadata');
    holdDashboard = false;
    holdConfig = true;
    const historyBeforeConfig = await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
        localStorage.removeItem('readify.playerState');
        localStorage.removeItem('readify.player');
        localStorage.setItem('readify.podcast-listening-history', ${JSON.stringify(JSON.stringify({
            [chapter.fingerprint_sha256]: {resume: 25, furthest: 25, duration: 120},
        }))});
        window.historyBeforeConfig = true;
    `});
    await cdp.send('Page.reload');
    await waitFor(`window.historyBeforeConfig && document.querySelector('audio')?.readyState >= 1`, 3000);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`), {paused: true, time: 25, visible: true}, 'Last listened chapter restores without waiting for config');
    await cdp.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: historyBeforeConfig.identifier});
    holdConfig = false;
    const historyOnly = await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
        localStorage.removeItem('readify.playerState');
        localStorage.removeItem('readify.player');
        localStorage.setItem('readify.podcast-listening-history', ${JSON.stringify(JSON.stringify({
            [chapter.fingerprint_sha256]: {resume: 25, furthest: 25, duration: 120},
        }))});
        window.historyOnlyFixture = true;
    `});
    await cdp.send('Page.reload');
    await waitFor(`window.historyOnlyFixture && !!document.querySelector('.podcast-title')`);
    await waitFor(`document.querySelector('audio')?.readyState >= 1`, 3000);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`), {paused: true, time: 25, visible: true}, 'History without selection restores player');
    await cdp.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: historyOnly.identifier});
    holdDashboard = true;
    holdConfig = true;
    const legacyOnly = await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
        localStorage.removeItem('readify.playerState');
        localStorage.setItem('readify.player', ${JSON.stringify(JSON.stringify({
            path: chapter.path, title: chapter.title, groupName: 'Test book', time: 25,
        }))});
    `});
    await cdp.send('Page.reload');
    await waitFor(`document.querySelector('audio')?.readyState >= 1`, 3000);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`), {paused: true, time: 25, visible: true}, 'Legacy last selection restores without config or dashboard');
    await cdp.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: legacyOnly.identifier});
    const delayedMetadata = await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source: `
        localStorage.setItem('readify.playerState', ${JSON.stringify(JSON.stringify({
            version: 1, path: chapter.path, time: 25,
        }))});
    `});
    await cdp.send('Page.reload');
    await waitFor(`document.querySelector('audio')?.readyState >= 1`, 3000);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
    })`), {paused: true, time: 25, visible: true}, 'Stored player restores without config or dashboard');
    await cdp.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: delayedMetadata.identifier});
    await evaluate(`window.delayedAudio = document.querySelector('audio'); delayedAudio.play()`);
    await waitFor(`!delayedAudio.paused && delayedAudio.currentTime > 25`);
    assert.equal(await evaluate(`navigator.mediaSession.metadata?.title`), '',
        'Skeletal saved selection has no title until library metadata arrives');
    const beforeMetadata = await evaluate(`delayedAudio.currentTime`);
    holdDashboard = false;
    for (const response of heldDashboardResponses) {
        response.setHeader('Content-Type', 'application/json');
        response.end(JSON.stringify(dashboard));
    }
    heldDashboardResponses.clear();
    await waitFor(`navigator.mediaSession.metadata?.title === '1. Test chapter'
        && navigator.mediaSession.metadata?.artist === 'Fixture author'`);
    const afterMetadata = await evaluate(`({
        same: delayedAudio === document.querySelector('audio'),
        paused: delayedAudio.paused, time: delayedAudio.currentTime,
        cover: new URL(navigator.mediaSession.metadata.artwork[0].src).searchParams.get('path'),
    })`);
    assert.equal(afterMetadata.same, true, 'Metadata enrichment preserves the playing audio node');
    assert.equal(afterMetadata.paused, false, 'Metadata enrichment does not pause playback');
    assert.ok(afterMetadata.time >= beforeMetadata, 'Metadata enrichment does not reset playback position');
    assert.equal(afterMetadata.cover, chapter.cover_path, 'Late library data fills native artwork');

    holdConfig = false;
    await cdp.send('Page.reload');
    await waitFor(`!!document.querySelector('.podcast-title')`);
    await evaluate(`document.querySelector('[role="tab"][aria-label="Books"]').click()`);
    await waitFor(`!!document.querySelector('.audiobook-title')`);
    await evaluate(`document.querySelector('.audiobook-title').click()`);
    await waitFor(`!!document.querySelector('.chapter-table tbody tr')`);
    await evaluate(`document.querySelector('.chapter-table tbody tr').click()`);
    await waitFor(`document.querySelector('audio').currentSrc.includes('chapter.wav')
        && !document.querySelector('audio').paused && document.querySelector('audio').readyState >= 1`);
    await evaluate(`document.querySelector('audio').playbackRate = 1.5;
        document.querySelector('#app')._vnode.component.setupState.seekForward = 60`);
    await waitFor(`document.querySelector('audio').playbackRate === 1.5`);
    await evaluate(`document.querySelector('audio').pause(); document.querySelector('audio').currentTime = 10`);
    await waitFor(`!document.querySelector('audio').seeking`);
    await evaluate(`nativeMediaActions.seekforward()`);
    await waitFor(`!document.querySelector('audio').seeking && document.querySelector('audio').currentTime === 70`);
    await evaluate(`nativeMediaActions.previoustrack()`);
    await waitFor(`document.querySelector('audio').currentTime === 0`);
    await evaluate(`nativeMediaActions.nexttrack()`);
    await waitFor(`document.querySelector('audio').currentSrc.includes('second.wav')
        && !document.querySelector('audio').paused`);
    await evaluate(`document.querySelector('audio').currentTime = 0.5`);
    await waitFor(`!document.querySelector('audio').seeking`);
    await evaluate(`nativeMediaActions.previoustrack()`);
    await waitFor(`document.querySelector('audio').currentSrc.includes('chapter.wav')
        && !document.querySelector('audio').paused`);
    await evaluate(`document.querySelector('#app')._vnode.component.setupState.sleepTimer = 'chapter'`);
    await waitFor(`document.querySelector('#app')._vnode.component.setupState.sleepTimer === 'chapter'`);
    await evaluate(`document.querySelector('audio').currentTime = document.querySelector('audio').duration - 0.05`);
    await waitFor(`document.querySelector('audio').ended && document.querySelector('audio').paused`);
    assert.equal(await evaluate(`document.querySelector('audio').currentSrc.includes('chapter.wav')`), true,
        'Sleep timer must stop before consuming the next queued file');
    assert.equal(await evaluate(`document.querySelector('#app')._vnode.component.setupState.sleepTimer`), 'off');
    await evaluate(`nativeMediaActions.nexttrack()`);
    await waitFor(`document.querySelector('audio').currentSrc.includes('second.wav')
        && !document.querySelector('audio').paused`);
    assert.equal(await evaluate(`nativeMediaActions.nexttrack`), null, 'Final queued chapter disables next');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
        width: 375, height: 800, deviceScaleFactor: 1, mobile: true,
    });
    assert.equal(await evaluate(`document.documentElement.scrollWidth <= innerWidth`), true,
        'Compact player fits mobile viewport');
    await cdp.send('Page.reload');
    await waitFor(`document.querySelector('audio')?.readyState >= 1`);
    assert.deepEqual(await evaluate(`({
        paused: document.querySelector('audio').paused,
        speed: document.querySelector('audio').playbackRate,
        skip: JSON.parse(localStorage.getItem('readify.playback-preferences')).seekForward,
        sleep: document.querySelector('#app')._vnode.component.setupState.sleepTimer,
    })`), {paused: true, speed: 1.5, skip: 60, sleep: 'off'},
    'Reload restores playback preferences without autoplay or a stale sleep timer');
    assert.deepEqual(await evaluate(`(() => {
        const metadata = navigator.mediaSession.metadata;
        return {title: metadata?.title, artist: metadata?.artist,
            cover: metadata?.artwork[0] && new URL(metadata.artwork[0].src).searchParams.get('path')};
    })()`), {title: '2. Second chapter', artist: 'Fixture author', cover: chapter.cover_path},
    'Reload republishes saved native metadata without autoplay');
    assert.deepEqual(cdp.errors, [], 'No browser runtime errors');
    const lastSelection = await evaluate(`JSON.parse(localStorage.getItem('readify.playerState'))`);
    await cdp.send('Page.navigate', {url: 'about:blank'});
    const {targetId} = await cdp.send('Target.createTarget', {url: 'about:blank'});
    const reopenedTargets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const reopened = await connect(reopenedTargets.find(target => target.id === targetId).webSocketDebuggerUrl);
    t.after(() => reopened.socket.close());
    await reopened.send('Runtime.enable');
    await reopened.send('Page.navigate', {url: `http://127.0.0.1:${server.address().port}/`});
    const deadline = Date.now() + 20000;
    while (!await reopened.evaluate(`document.querySelector('audio')?.readyState >= 1`)) {
        assert.ok(Date.now() < deadline, 'Reopened tab must restore the last selected audio');
        await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.deepEqual(await reopened.evaluate(`({
        paused: document.querySelector('audio').paused,
        time: document.querySelector('audio').currentTime,
        visible: getComputedStyle(document.querySelector('#playerBar')).display !== 'none',
        path: JSON.parse(localStorage.getItem('readify.playerState')).path,
    })`), {paused: true, time: lastSelection.time, visible: true, path: lastSelection.path},
    'Reopening in a new tab preserves the last selected chapter and position without autoplay');
    assert.deepEqual(reopened.errors, [], 'No browser runtime errors after reopening');
});
