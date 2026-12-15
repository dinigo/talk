import * as api from './api/client.js';
import {appendNotification, countFreshItems, isNavigationView, viewFromHash} from './shell/navigation.mjs';
import {PlayerBreadcrumb} from './player/breadcrumb.js';
import {AddContentDialog} from './shell/add-content-dialog.js';
import {themeOptions} from './shell/theme.js?v=20261022-3';
import {usePlayer} from './player/player.js?v=20261022-5';
import {
    attachListeningHistory, lastListenedSelection, recordListeningProgress, setManualPlayed,
} from './podcasts/discovery-utils.mjs';
import {coverUrlForItem, resetBookProgress, setBookManualPlayed} from './audiobooks/discovery-utils.mjs?v=20261022-5';
import {
    LIBRARY_ACTIONS, CANCEL_JOB, JobOngoing, JobQueued, JobError,
} from './shell/components.js';
import {PodcastDiscovery} from './podcasts/discovery.js';
import {AudiobookDiscovery} from './audiobooks/discovery.js?v=20261022-5';

const POLL_INTERVAL_MS = 5000;
const LISTENING_HISTORY_STORAGE_KEY = 'readify.podcast-listening-history';
const BOOK_OVERRIDES_STORAGE_KEY = 'readify.audiobook-overrides';

function legacyCopyToClipboard(text) {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    let copied = false;
    try {
        copied = document.execCommand('copy');
    } catch (err) { /* fall through to prompt below */ }
    document.body.removeChild(textarea);
    return copied;
}

function loadListeningHistory() {
    try {
        return JSON.parse(localStorage.getItem(LISTENING_HISTORY_STORAGE_KEY)) || {};
    } catch (error) {
        return {};
    }
}

function loadBookOverrides() {
    try {
        return JSON.parse(localStorage.getItem(BOOK_OVERRIDES_STORAGE_KEY)) || {};
    } catch (error) {
        return {};
    }
}

const {
    computed, createApp, nextTick, reactive, ref, shallowRef, onMounted, onUnmounted, provide,
    useTemplateRef, watch,
} = Vue;

const App = {
    components: {
        JobOngoing, JobQueued, JobError, PodcastDiscovery, AudiobookDiscovery, PlayerBreadcrumb,
        AddContentDialog,
    },
    setup() {
        const voiceOptions = shallowRef([]);
        const introOptions = shallowRef([]);
        const podcastView = useTemplateRef('podcastView');
        const audiobookView = useTemplateRef('audiobookView');
        const jobsView = useTemplateRef('jobsView');
        const addDialogVisible = ref(false);
        const listeningHistory = ref(loadListeningHistory());
        const bookOverrides = ref(loadBookOverrides());
        const activeView = ref(viewFromHash(window.location.hash));

        const ongoing = shallowRef([]);
        const queued = shallowRef([]);
        const failed = shallowRef([]);
        const sections = shallowRef([]);
        const podcastSection = computed(() =>
            sections.value.find(section => section.name === 'podcasts'));
        const audiobookSection = computed(() =>
            sections.value.find(section => section.name === 'audiobooks'));
        const jobCount = computed(() =>
            ongoing.value.length + queued.value.length + failed.value.length);
        const freshnessNow = ref(new Date());
        const newPodcastCount = computed(() => countFreshItems(podcastSection.value, freshnessNow.value));
        const newBookCount = computed(() => countFreshItems(audiobookSection.value, freshnessNow.value));
        const notifications = ref([]);
        let notificationSequence = 0;
        function notify(message, {severity = 'info', duration = 5000} = {}) {
            notifications.value = appendNotification(notifications.value, message, {
                id: ++notificationSequence, severity, duration,
            });
        }

        function dismissNotification(id) {
            notifications.value = notifications.value.filter(message => message.id !== id);
        }

        function navigate(view) {
            if (!isNavigationView(view)) return;
            activeView.value = view;
            if (window.location.hash !== `#${view}`) window.location.hash = view;
            scrollViewToTop(view);
        }

        function onHashChange() {
            const view = viewFromHash(window.location.hash);
            activeView.value = view;
            scrollViewToTop(view);
        }

        function scrollViewToTop(view) {
            const views = {
                podcasts: podcastView,
                audiobooks: audiobookView,
                jobs: jobsView,
            };
            nextTick(() => views[view].value?.scrollTo({top: 0}));
        }

        function openAddDialog() {
            addDialogVisible.value = true;
        }

        async function onConverted() {
            navigate('jobs');
            await refreshDashboard();
        }

        // ─── Player ──────────────────────────────────────────────────────────
        function updateListeningHistory(update) {
            listeningHistory.value = update(listeningHistory.value);
            try {
                localStorage.setItem(
                    LISTENING_HISTORY_STORAGE_KEY, JSON.stringify(listeningHistory.value),
                );
            } catch (error) {
                console.warn('Could not save podcast listening history', error);
            }
        }

        // Book completion overrides live in their own store, independent from the
        // fingerprint-keyed chapter listening history, so marking a book complete
        // (or reopening it) never touches individual chapter progress.
        function updateBookOverrides(update) {
            bookOverrides.value = update(bookOverrides.value);
            try {
                localStorage.setItem(BOOK_OVERRIDES_STORAGE_KEY, JSON.stringify(bookOverrides.value));
            } catch (error) {
                console.warn('Could not save audiobook completion overrides', error);
            }
        }

        const player = usePlayer(useTemplateRef('playerEl'), (item, time, duration) => {
            updateListeningHistory(history => recordListeningProgress(history, item, time, duration));
        }, (item, fallbackResume) => attachListeningHistory({
            ...item,
            ...(fallbackResume !== undefined ? {
                resume: listeningHistory.value[item.fingerprint_sha256]?.resume ?? fallbackResume,
            } : {}),
        }, listeningHistory.value));
        const failedCover = ref(null);
        const playerCoverUrl = computed(() => coverUrlForItem(sections.value, player.current.value?.path));
        const playerCover = computed(() =>
            playerCoverUrl.value && playerCoverUrl.value !== failedCover.value ? playerCoverUrl.value : null);
        const onPlayerCoverError = () => { failedCover.value = playerCoverUrl.value; };

        // ─── Library actions, shared with the row components ─────────────────
        function download(path) {
            const link = document.createElement('a');
            link.href = api.libraryDownloadUrl(path);
            link.download = '';
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
        }

        async function copyLink(path) {
            const url = api.absoluteLibraryUrl(path);
            if (navigator.clipboard && navigator.clipboard.writeText) {
                try {
                    await navigator.clipboard.writeText(url);
                    notify('Link copied to clipboard.', {severity: 'success'});
                    return;
                } catch (err) {
                    console.log(`Error copying the link automagically: ${err}`);
                }
            }
            if (legacyCopyToClipboard(url)) {
                notify('Link copied to clipboard.', {severity: 'success'});
            } else {
                window.prompt('Copy this link:', url);
            }
        }

        async function remove(path, label) {
            if (!confirm(`Delete “${label}” from disk? This cannot be undone.`)) return;
            try {
                await api.deleteLibraryItem(path);
                await refreshDashboard();
            } catch (err) {
                notify(`Delete failed: ${err.message}`, {severity: 'error'});
            }
        }

        provide(LIBRARY_ACTIONS, {
            play: player.play,
            playQueue: player.playQueue,
            current: player.current,
            download,
            copyLink,
            remove,
            listeningHistory,
            setListeningHistory: history => updateListeningHistory(() => history),
            setManualPlayed: (fingerprint, played) => updateListeningHistory(history =>
                setManualPlayed(history, fingerprint, played)),
            bookOverrides,
            resetBookProgress: book => {
                const reset = resetBookProgress(listeningHistory.value, bookOverrides.value, book);
                updateListeningHistory(() => reset.history);
                updateBookOverrides(() => reset.overrides);
            },
            setBookManualPlayed: (path, played) => updateBookOverrides(overrides =>
                setBookManualPlayed(overrides, path, played)),
        });

        async function removeJob(jobId) {
            try {
                await api.deleteJob(jobId);
                await refreshDashboard();
            } catch (err) {
                console.error('Error removing job', err);
                notify(`Failed to remove job: ${err.message}`, {severity: 'error'});
            }
        }

        async function cancelJob(jobId) {
            try {
                const result = await api.cancelJob(jobId);
                const jobs = [...ongoing.value, ...queued.value, ...failed.value].map(job =>
                    job.job_id === jobId ? {...job, status: result.status} : job);
                ongoing.value = jobs.filter(job => ['running', 'cancelling'].includes(job.status));
                queued.value = jobs.filter(job => job.status === 'queued');
                failed.value = jobs.filter(job => ['error', 'cancelled'].includes(job.status));
                await refreshDashboard();
            } catch (err) {
                notify(`Failed to cancel job: ${err.message}`, {severity: 'error'});
            }
        }
        provide(CANCEL_JOB, cancelJob);

        // ─── Dashboard polling ───────────────────────────────────────────────
        // Job state is tracked outside reactivity: it only drives Message
        // transitions (finished/failed) so we don't re-notify on every poll.
        let dashboardReachable = true;
        let restoredPlayer = false;
        const previousJobStatus = new Map();
        const notifiedErrorJobIds = new Set();

        function showCompletion(job) {
            const label = job.title || job.filename || job.job_id.slice(0, 8);
            notify(`Conversion complete: ${label}.`, {severity: 'success'});
        }

        function trackTransitions(jobs) {
            const currentJobIds = new Set();
            jobs.forEach(job => {
                currentJobIds.add(job.job_id);
                const previous = previousJobStatus.get(job.job_id);
                if (job.status === 'running' && previous === 'queued') {
                    notify(`Converting "${job.title || job.job_id.slice(0, 8)}"…`);
                } else if (job.status === 'error' && !notifiedErrorJobIds.has(job.job_id)) {
                    notify(`Conversion failed: ${job.error || 'unknown error'}`, {severity: 'error'});
                    notifiedErrorJobIds.add(job.job_id);
                } else if (job.status === 'done' && previous && previous !== 'done') {
                    showCompletion(job);
                } else if (job.status === 'cancelled' && previous && previous !== 'cancelled') {
                    notify('Conversion cancelled. Completed audio has been kept.');
                }
                previousJobStatus.set(job.job_id, job.status);
            });

            previousJobStatus.forEach((status, jobId) => {
                if (currentJobIds.has(jobId)) return;
                previousJobStatus.delete(jobId);
                notifiedErrorJobIds.delete(jobId);
            });
        }

        async function refreshDashboard() {
            freshnessNow.value = new Date();
            let jobs, library;
            try {
                ({jobs, library} = await api.fetchDashboard());
                if (!dashboardReachable) {
                    notify('Connection restored.', {severity: 'success'});
                    dashboardReachable = true;
                }
            } catch (err) {
                if (dashboardReachable) {
                    notify(`Connection lost: ${err.message}`, {severity: 'error'});
                    dashboardReachable = false;
                }
                return;
            }

            player.updateLibrary(library);
            sections.value = library.sections || [];
            trackTransitions(jobs);
            ongoing.value = jobs.filter(job => ['running', 'cancelling'].includes(job.status));
            queued.value = jobs.filter(job => job.status === 'queued');
            failed.value = jobs.filter(job => ['error', 'cancelled'].includes(job.status));
            if (!restoredPlayer) {
                player.restore(library, lastListenedSelection(library, listeningHistory.value));
                restoredPlayer = true;
            }
        }

        onMounted(async () => {
            player.restore();
            refreshDashboard();
            api.loadPublicBaseUrl();
            window.addEventListener('hashchange', onHashChange);
            try {
                const config = await api.fetchConfig();
                const voices = Object.entries(config.voices)
                    .map(([name, voice]) => ({name, display: voice.display}));
                voiceOptions.value = [{name: 'random', display: 'Random 🎲'}, ...voices];
                introOptions.value = [
                    {name: 'none', display: 'None'},
                    {name: 'random', display: 'Random 🎲'},
                    ...Object.keys(config.clips || {}).map(name => ({name, display: name})),
                ];
            } catch (err) {
                notify(`Could not load config: ${err.message}`, {severity: 'error'});
            }
        });

        const timer = setInterval(() => refreshDashboard(), POLL_INTERVAL_MS);
        onUnmounted(() => {
            clearInterval(timer);
            window.removeEventListener('hashchange', onHashChange);
        });

        return {
            voiceOptions, introOptions, addDialogVisible, openAddDialog, onConverted,
            ongoing, queued, failed, sections, removeJob,
            podcastSection, audiobookSection, jobCount, newPodcastCount, newBookCount,
            notifications, dismissNotification,
            activeView, navigate, ...player, playerCover, onPlayerCoverError,
        };
    },
};

const app = createApp(App);
app.use(PrimeVue.Config, {
    theme: themeOptions,
});
app.component('p-button', PrimeVue.Button);
app.component('p-card', PrimeVue.Card);
app.component('p-message', PrimeVue.Message);
app.component('p-progressbar', PrimeVue.ProgressBar);
app.component('p-input-text', PrimeVue.InputText);
app.component('p-textarea', PrimeVue.Textarea);
app.component('p-float-label', PrimeVue.FloatLabel);
app.component('p-icon-field', PrimeVue.IconField);
app.component('p-input-icon', PrimeVue.InputIcon);
app.component('p-select', PrimeVue.Select);
app.component('p-multiselect', PrimeVue.MultiSelect);
app.component('p-select-button', PrimeVue.SelectButton);
app.component('p-toggleswitch', PrimeVue.ToggleSwitch);
app.component('p-datatable', PrimeVue.DataTable);
app.component('p-column', PrimeVue.Column);
app.component('p-tag', PrimeVue.Tag);
app.component('p-menu', PrimeVue.Menu);
app.component('p-badge', PrimeVue.Badge);
app.component('p-overlay-badge', PrimeVue.OverlayBadge);
app.component('p-chip', PrimeVue.Chip);
app.component('p-breadcrumb', PrimeVue.Breadcrumb);
app.component('p-tabs', PrimeVue.Tabs);
app.component('p-tab-list', PrimeVue.TabList);
app.component('p-tab', PrimeVue.Tab);
app.component('p-tab-panels', PrimeVue.TabPanels);
app.component('p-tab-panel', PrimeVue.TabPanel);
app.component('p-dialog', PrimeVue.Dialog);
app.component('p-panel', PrimeVue.Panel);
app.component('p-splitbutton', PrimeVue.SplitButton);
app.component('p-avatar', PrimeVue.Avatar);
app.directive('tooltip', PrimeVue.Tooltip);
app.component('p-accordion', PrimeVue.Accordion);
app.component('p-accordion-panel', PrimeVue.AccordionPanel);
app.component('p-accordion-header', PrimeVue.AccordionHeader);
app.component('p-accordion-content', PrimeVue.AccordionContent);
app.mount('#app');
