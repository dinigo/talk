// Shared handlers for library rows, provided by the root app so the
// section → group → item chain doesn't have to re-emit every event.
export const LIBRARY_ACTIONS = Symbol('library-actions');
export const CANCEL_JOB = Symbol('cancel-job');

const {computed, inject, ref} = Vue;

function cancellationControls(props) {
    const cancelJob = inject(CANCEL_JOB);
    const requesting = ref(false);
    const cancelling = computed(() => requesting.value || props.job.status === 'cancelling');
    async function cancel() {
        if (cancelling.value) return;
        requesting.value = true;
        try {
            await cancelJob(props.job.job_id);
        } finally {
            requesting.value = false;
        }
    }
    return {jobIcon, cancelling, cancel};
}

export const ProgressRow = {
    props: {job: {type: Object, required: true}},
    setup(props) {
        const percent = computed(() => {
            const raw = (props.job.progress && props.job.progress.percent) || 0;
            return Math.min(100, Math.max(0, raw));
        });
        const label = computed(() => {
            const eta = props.job.progress && props.job.progress.eta;
            const value = `${percent.value.toFixed(0)}%`;
            return eta ? `${value} — ETA ${eta}` : value;
        });
        return {percent, label};
    },
    template: `
        <div class="progress-row">
            <p-progressbar :value="percent" :show-value="false"></p-progressbar>
            <span class="progress-text">{{ label }}</span>
        </div>`,
};

function jobIcon(job) {
    return job.kind === 'audiobook' ? '📕' : '📄';
}

export const JobOngoing = {
    components: {ProgressRow},
    props: {job: {type: Object, required: true}},
    setup: cancellationControls,
    template: `
        <li class="element-row job-item">
            <span class="element-name">{{ jobIcon(job) }} {{ job.title || '(untitled)' }}</span>
            <progress-row :job="job"></progress-row>
            <span class="element-actions">
                <small v-if="cancelling" class="job-meta" role="status">
                    Cancelling after the current batch…
                </small>
                <p-button type="button" label="Cancel" severity="secondary" variant="text"
                          :disabled="cancelling" @click="cancel"></p-button>
            </span>
        </li>`,
};

export const JobQueued = {
    props: {
        job: {type: Object, required: true},
        position: {type: Number, required: true},
    },
    setup: cancellationControls,
    template: `
        <li class="element-row job-item">
            <span class="element-name">
                {{ jobIcon(job) }} {{ job.title || job.job_id.slice(0, 8) }}
            </span>
            <span class="element-actions">
                <small class="job-meta">#{{ position }} in queue</small>
                <p-button type="button" label="Cancel" severity="secondary" variant="text"
                          :disabled="cancelling" @click="cancel"></p-button>
            </span>
        </li>`,
};

export const JobError = {
    props: {job: {type: Object, required: true}},
    emits: ['remove'],
    setup: () => ({jobIcon}),
    template: `
        <li class="element-row job-item">
            <span class="element-name">
                {{ jobIcon(job) }} {{ job.title || job.filename || '(untitled)' }}
            </span>
            <span class="element-actions">
                <small v-if="job.status === 'cancelled'" class="job-meta">Cancelled</small>
                <small v-else class="job-error">Error: {{ job.error || 'failed' }}</small>
                <p-button type="button" icon="pi pi-times" severity="danger" variant="text"
                          rounded aria-label="Remove" @click="$emit('remove', job.job_id)"></p-button>
            </span>
        </li>`,
};
