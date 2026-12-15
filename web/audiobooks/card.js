import {formatAddedAge, formatDuration, isFresh} from '../podcasts/discovery-utils.mjs';
import {audiobookResume} from './discovery-utils.mjs?v=20261022-5';
import {AudiobookChapters} from './chapters.js?v=20261022-5';

const {computed, ref} = Vue;

const STATUS_LABELS = {new: 'New', started: 'Started', completed: 'Completed'};
const STATUS_ICONS = {
    new: 'pi pi-sparkles', started: 'pi pi-headphones', completed: 'pi pi-check-circle',
};
const RESUME_LABELS = {start: 'Start', continue: 'Continue', restart: 'Listen again'};

// Mobile presentation of one book: cover and details side by side, a split
// play button showing where playback resumes, then the collapsible chapters.
export const AudiobookCard = {
    components: {AudiobookChapters},
    props: {
        book: {type: Object, required: true},
        expanded: {type: Boolean, default: false},
        menuItems: {type: Array, required: true},
    },
    emits: ['toggle', 'play', 'play-chapter'],
    setup(props) {
        const coverFailed = ref(false);
        const resume = computed(() => audiobookResume(props.book));
        return {
            coverFailed, resume, formatAddedAge, formatDuration, isFresh,
            STATUS_LABELS, STATUS_ICONS, RESUME_LABELS,
        };
    },
    template: `
        <article class="audiobook-card" :class="{'played-book': book.played}">
            <div class="audiobook-summary">
                <img v-if="book.cover_url && !coverFailed" class="audiobook-cover" :src="book.cover_url"
                     :alt="'Cover of ' + book.title" loading="lazy" @error="coverFailed = true">
                <div v-else class="audiobook-cover audiobook-cover-empty" aria-hidden="true">
                    <i class="pi pi-book"></i>
                </div>
                <div class="audiobook-info">
                    <button class="audiobook-title" type="button" :aria-expanded="expanded"
                            @click="$emit('toggle')">
                        <span class="audiobook-title-text"><p-badge
                            v-if="isFresh(book.created_at)" severity="success"
                            class="freshness-badge" aria-label="Added within 24 hours"></p-badge>{{ book.title }}</span>
                        <i :class="['pi', expanded ? 'pi-chevron-down' : 'pi-chevron-right']"
                           class="audiobook-chevron" aria-hidden="true"></i>
                    </button>
                    <span class="audiobook-author">{{ book.author }}</span>
                    <p-chip :label="STATUS_LABELS[book.status]" :icon="STATUS_ICONS[book.status]"
                            class="audiobook-status" :class="'audiobook-status-' + book.status"></p-chip>
                    <dl class="audiobook-facts">
                        <dt><i class="pi pi-plus-circle" aria-hidden="true"></i>Added</dt>
                        <dd>{{ formatAddedAge(book.created_at) }}</dd>
                        <dt><i class="pi pi-clone" aria-hidden="true"></i>Chapters</dt>
                        <dd>{{ book.chapter_count }}</dd>
                        <dt><i class="pi pi-clock" aria-hidden="true"></i>Duration</dt>
                        <dd>{{ formatDuration(book.duration_seconds) }}</dd>
                    </dl>
                </div>
            </div>
            <div v-if="resume" class="audiobook-resume">
                <p-splitbutton :model="menuItems" size="large" fluid :aria-label="RESUME_LABELS[resume.mode] + ' ' + book.title"
                               @click="$emit('play', resume.queue)">
                    <span class="resume-label">
                        <i class="pi pi-play-circle" aria-hidden="true"></i>
                        <span class="resume-text">
                            <strong>{{ RESUME_LABELS[resume.mode] }}</strong>
                            <small>Chapter {{ resume.chapter.number }}</small>
                        </span>
                    </span>
                </p-splitbutton>
            </div>
            <audiobook-chapters v-if="expanded" :chapters="book.chapters"
                                @play="chapter => $emit('play-chapter', chapter)"></audiobook-chapters>
        </article>`,
};
