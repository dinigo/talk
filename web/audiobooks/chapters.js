import {formatDuration} from '../podcasts/discovery-utils.mjs';
import {chapterProgressPercent} from './discovery-utils.mjs?v=20261022-5';
import {LIBRARY_ACTIONS} from '../shell/components.js';

const {inject} = Vue;

export const AudiobookChapters = {
    props: {chapters: {type: Array, required: true}},
    emits: ['play'],
    setup() {
        const actions = inject(LIBRARY_ACTIONS);
        const isPlaying = chapter => actions.current.value?.path === chapter.path;
        const chapterClass = chapter => [
            chapter.played ? 'played-chapter' : '', isPlaying(chapter) ? 'playing-chapter' : '',
        ].filter(Boolean).join(' ');
        const inProgress = chapter => isPlaying(chapter)
            || (chapterProgressPercent(chapter) > 0 && chapterProgressPercent(chapter) < 100);
        return {chapterClass, inProgress, chapterProgressPercent, formatDuration};
    },
    template: `
        <p-datatable v-if="chapters.length" :value="chapters" data-key="path"
                     :row-class="chapterClass" class="chapter-table"
                     @row-click="$emit('play', $event.data)">
            <p-column field="number" body-class="chapter-number-cell">
                <template #body="{data}">
                    <p-avatar :label="String(data.number)" shape="circle"></p-avatar>
                </template>
            </p-column>
            <p-column field="displayTitle" body-class="chapter-title-cell">
                <template #body="{data}">
                    <span class="chapter-title" :title="data.displayTitle">{{ data.displayTitle }}</span>
                    <small class="chapter-duration">{{ formatDuration(data.duration_seconds) }}</small>
                    <p-progressbar v-if="inProgress(data)" :value="chapterProgressPercent(data)"
                                   :show-value="false" aria-label="Chapter progress"></p-progressbar>
                </template>
            </p-column>
            <p-column body-class="chapter-action-cell">
                <template #body>
                    <i class="pi pi-chevron-right" aria-hidden="true"></i>
                </template>
            </p-column>
        </p-datatable>
        <p v-else class="metadata-warning">No playable chapter metadata is available.</p>`,
};
