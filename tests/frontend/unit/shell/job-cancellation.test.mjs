import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {appendNotification, isNavigationView, viewFromHash} from '../../../../web/shell/navigation.mjs';

const componentsSource = await readFile(new URL('../../../../web/shell/components.js', import.meta.url), 'utf8');
const appSource = await readFile(new URL('../../../../web/app.js', import.meta.url), 'utf8');
const clientSource = await readFile(new URL('../../../../web/api/client.js', import.meta.url), 'utf8');
const {cancelJob} = await import(`data:text/javascript;base64,${Buffer.from(clientSource).toString('base64')}`);
const ref = value => ({value});
const computed = read => ({get value() { return read(); }});

function setup() {
    const provided = new Map();
    const requests = [];
    let jobs = [];
    let cancel = async id => {
        jobs = jobs.map(job => job.job_id === id ? {...job, status: 'cancelling'} : job);
        return {job_id: id, status: 'cancelling'};
    };
    let poll;
    const context = vm.createContext({
        Vue: {
            ref, shallowRef: ref, computed, reactive: value => value, watch() {},
            useTemplateRef: () => ref(null), nextTick() {}, onMounted() {}, onUnmounted() {},
            provide: (key, value) => provided.set(key, value),
            inject: key => provided.get(key),
        },
        api: {
            fetchDashboard: async () => ({jobs, library: {sections: []}}),
            cancelJob: async id => { requests.push(['cancel', id]); return cancel(id); },
            deleteJob: async id => {
                requests.push(['delete', id]);
                jobs = jobs.filter(job => job.job_id !== id);
            },
        },
        usePlayer: () => ({current: ref(null), restore() {}, updateLibrary() {}}),
        lastListenedSelection: () => null,
        PlayerBreadcrumb: {}, AddContentDialog: {}, PodcastDiscovery: {}, AudiobookDiscovery: {},
        appendNotification, isNavigationView, viewFromHash,
        window: {location: {hash: '#jobs'}},
        localStorage: {getItem: () => null},
        setInterval: callback => { poll = callback; return 1; },
        clearInterval() {},
        console,
    });
    vm.runInContext(`{${componentsSource.replace(/export const /g, 'globalThis.')}}`, context);
    const app = appSource.replace(/^import[\s\S]*?;\n/gm, '')
        .split('const app = createApp(App);')[0]
        .replace('const App =', 'globalThis.App =');
    vm.runInContext(app, context);
    const state = context.App.setup();
    return {
        state, context, requests, poll: () => poll(),
        cancel: id => provided.get(context.CANCEL_JOB)(id),
        setJobs: next => { jobs = next; },
        setCancel: next => { cancel = next; },
    };
}

test('API cancellation uses non-destructive POST with encoded job identity', async t => {
    let request;
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        request = {url, ...options};
        return {ok: true, json: async () => ({status: 'cancelling'})};
    });
    assert.deepEqual(await cancelJob('job / one'), {status: 'cancelling'});
    assert.equal(request.url, '/convert/jobs/job%20%2F%20one/cancel');
    assert.equal(request.method, 'POST');
});

test('running Cancel stays pending and counted until the worker acknowledges cancellation', async () => {
    const harness = setup();
    harness.setJobs([{job_id: 'one', status: 'running', title: 'Book'}]);
    await harness.poll();
    const props = {job: harness.state.ongoing.value[0]};
    const controls = harness.context.JobOngoing.setup(props);
    let finishRequest;
    harness.setCancel(() => new Promise(resolve => { finishRequest = resolve; }));
    const request = controls.cancel();
    assert.equal(controls.cancelling.value, true);
    await controls.cancel();
    assert.equal(harness.requests.length, 1);
    harness.setJobs([{...props.job, status: 'cancelling'}]);
    finishRequest({status: 'cancelling'});
    await request;
    props.job = harness.state.ongoing.value[0];
    assert.equal(controls.cancelling.value, true);
    assert.equal(harness.state.ongoing.value[0].status, 'cancelling');
    assert.equal(harness.state.jobCount.value, 1);
    assert.deepEqual(harness.requests, [['cancel', 'one']]);
    assert.match(harness.context.JobOngoing.template, /Cancelling after the current batch/);
    assert.match(harness.context.JobOngoing.template, /:disabled="cancelling" @click="cancel"/);
});

test('cancelled jobs are removable terminal entries, not failures or completions', async () => {
    const harness = setup();
    harness.setJobs([{job_id: 'one', status: 'running'}]);
    await harness.poll();
    harness.setJobs([{job_id: 'one', status: 'cancelled'}]);
    await harness.poll();
    assert.equal(harness.state.ongoing.value.length, 0);
    assert.equal(harness.state.failed.value[0].status, 'cancelled');
    assert.equal(harness.state.jobCount.value, 1);
    const messages = harness.state.notifications.value.map(notification => notification.text).join(' ');
    assert.match(messages, /Conversion cancelled/);
    assert.doesNotMatch(messages, /Conversion failed|Conversion complete/);
    assert.match(harness.context.JobError.template, /job.status === 'cancelled'/);
    await harness.state.removeJob('one');
    assert.equal(harness.state.jobCount.value, 0);
    assert.deepEqual(harness.requests, [['delete', 'one']]);
});

test('queued cancellation becomes terminal immediately and shares Cancel controls', async () => {
    const harness = setup();
    harness.setJobs([{job_id: 'one', status: 'queued'}]);
    await harness.poll();
    harness.setCancel(async () => {
        harness.setJobs([{job_id: 'one', status: 'cancelled'}]);
        return {status: 'cancelled'};
    });
    const controls = harness.context.JobQueued.setup({job: harness.state.queued.value[0]});
    await controls.cancel();
    assert.equal(harness.state.queued.value.length, 0);
    assert.equal(harness.state.failed.value[0].status, 'cancelled');
    assert.match(harness.context.JobQueued.template, /label="Cancel"/);
});

test('a completion winning the cancellation race stays a successful completion', async () => {
    const harness = setup();
    harness.setJobs([{job_id: 'one', status: 'running'}]);
    await harness.poll();
    harness.setCancel(async () => {
        harness.setJobs([{job_id: 'one', status: 'done'}]);
        return {status: 'done'};
    });
    await harness.cancel('one');
    assert.equal(harness.state.jobCount.value, 0);
    const messages = harness.state.notifications.value.map(notification => notification.text).join(' ');
    assert.match(messages, /Conversion complete/);
    assert.doesNotMatch(messages, /cancelled|failed/);
});

test('failed cancellation re-enables the control and reports the API error', async () => {
    const harness = setup();
    harness.setJobs([{job_id: 'one', status: 'running'}]);
    await harness.poll();
    harness.setCancel(async () => { throw Error('offline'); });
    const controls = harness.context.JobOngoing.setup({job: harness.state.ongoing.value[0]});
    await controls.cancel();
    assert.equal(controls.cancelling.value, false);
    assert.equal(harness.state.ongoing.value[0].status, 'running');
    assert.equal(harness.state.notifications.value.at(-1).severity, 'error');
});
