import {formatAddedAge, formatDuration, isFresh, startPlaybackQueue} from '../podcasts/discovery-utils.mjs';
import {
    buildAudiobookRows, filterAudiobooks, queueChapterContinuation, sortAudiobooks,
} from './discovery-utils.mjs?v=20261022-5';
import {LIBRARY_ACTIONS} from '../shell/components.js';
import {AudiobookCard} from './card.js?v=20261022-5';
import {AudiobookChapters} from './chapters.js?v=20261022-5';

const PREFERENCES_KEY = 'readify.audiobook-discovery';
const {computed, inject, onBeforeUnmount, reactive, ref, watch} = Vue;
const MOBILE_QUERY = '(max-width: 640px)';

function loadPreferences() {
    try {
        return JSON.parse(localStorage.getItem(PREFERENCES_KEY)) || {};
    } catch (error) {
        return {};
    }
}

export const AudiobookDiscovery = {
    components: {AudiobookCard, AudiobookChapters},
    props: {section: {type: Object, required: true}},
    setup(props) {
        const actions = inject(LIBRARY_ACTIONS);
        const saved = loadPreferences();
        const search = ref(saved.search || '');
        const authors = ref(saved.authors || []);
        const savedStatus = saved.status === 'played' ? 'completed'
            : saved.status === 'unplayed' ? 'all'
                : saved.status;
        const status = ref(['new', 'started', 'completed'].includes(savedStatus) ? savedStatus : 'all');
        const hideCompleted = ref(Boolean(saved.hideCompleted));
        const rows = ref(saved.rows || 25);
        const first = ref(0);
        const expandedRows = ref({});
        const failedCovers = reactive({});
        const menus = reactive({});
        const mobileQuery = window.matchMedia(MOBILE_QUERY);
        const isMobile = ref(mobileQuery.matches);
        const syncMobile = event => { isMobile.value = event.matches; };
        mobileQuery.addEventListener('change', syncMobile);
        onBeforeUnmount(() => mobileQuery.removeEventListener('change', syncMobile));
        const statusOptions = [
            {label: 'All statuses', value: 'all'},
            {label: 'New', value: 'new'},
            {label: 'Started', value: 'started'},
            {label: 'Completed', value: 'completed'},
        ];

        const books = computed(() => buildAudiobookRows(
            props.section.groups, actions.listeningHistory.value, actions.bookOverrides.value));
        const authorOptions = computed(() => [...new Set(books.value.map(book => book.author))]
            .sort().map(author => ({label: author, value: author})));
        const filteredBooks = computed(() => filterAudiobooks(books.value, {
            search: search.value,
            authors: authors.value,
            status: status.value,
            hideCompleted: hideCompleted.value,
        }));
        const visibleBooks = computed(() => sortAudiobooks(filteredBooks.value));

        watch([search, authors, status, hideCompleted, rows], () => {
            try {
                localStorage.setItem(PREFERENCES_KEY, JSON.stringify({
                    search: search.value,
                    authors: authors.value,
                    status: status.value,
                    hideCompleted: hideCompleted.value,
                    rows: rows.value,
                }));
            } catch (error) {
                console.warn('Could not save audiobook discovery preferences', error);
            }
        }, {deep: true});

        function toggleExpansion(book) {
            expandedRows.value = expandedRows.value[book.path] ? {} : {[book.path]: true};
        }

        function menuItems(book) {
            return [
                {
                    label: book.played ? 'Mark not completed' : 'Mark completed',
                    icon: book.played ? 'pi pi-circle' : 'pi pi-check-circle',
                    command: () => actions.setBookManualPlayed(book.path, !book.played),
                },
                {
                    label: 'Reset progress',
                    icon: 'pi pi-refresh',
                    command: () => actions.resetBookProgress(book),
                },
                {
                    label: 'Download',
                    icon: 'pi pi-download',
                    command: () => actions.download(book.path),
                },
                {
                    label: 'Copy link',
                    icon: 'pi pi-link',
                    command: () => actions.copyLink(book.path),
                },
                {
                    label: 'Delete',
                    icon: 'pi pi-trash',
                    command: () => actions.remove(book.path, book.title),
                },
            ];
        }

        function toggleMenu(event, book) {
            menus[book.path].toggle(event);
        }

        function playAll(book) {
            actions.playQueue(startPlaybackQueue(book.chapters));
        }

        function playChapter(book, chapter) {
            actions.playQueue(queueChapterContinuation(book.chapters, chapter));
        }

        function isExpanded(book) {
            return Boolean(expandedRows.value[book.path]);
        }

        function rowClass(book) {
            return book.played ? 'played-book' : '';
        }

        return {
            actions, search, authors, status, hideCompleted, rows, first,
            expandedRows, menus, authorOptions, statusOptions, filteredBooks, visibleBooks,
            failedCovers, isMobile, isExpanded,
            menuItems, toggleMenu, toggleExpansion, playAll, playChapter, rowClass,
            formatAddedAge, formatDuration, isFresh,
        };
    },
    template: `
        <section id="audiobooks" class="audiobook-discovery" aria-label="Audiobook discovery">
            <div class="audiobook-discovery-heading">
               <span>Showing {{ filteredBooks.length }} books</span>
            </div>
            <div class="audiobook-filters">
                <p-icon-field class="audiobook-search">
                    <p-input-icon class="pi pi-search"></p-input-icon>
                    <p-input-text v-model="search" type="search" fluid
                                  aria-label="Search books"
                                  placeholder="Search books"></p-input-text>
                </p-icon-field>
                <p-multiselect v-model="authors" :options="authorOptions" option-label="label"
                               option-value="value" filter display="chip" placeholder="All authors"
                               aria-label="Filter authors"></p-multiselect>
                <p-select v-model="status" :options="statusOptions" option-label="label"
                          option-value="value" aria-label="Filter status"></p-select>
                <label class="hide-completed">
                    <p-toggleswitch v-model="hideCompleted"></p-toggleswitch> Hide completed
                </label>
            </div>
            <p-datatable v-if="isMobile" :value="visibleBooks" data-key="path" paginator
                         v-model:first="first" v-model:rows="rows"
                         :rows-per-page-options="[25, 50, 100]" class="audiobook-cards">
                <p-column>
                    <template #body="{data}">
                        <audiobook-card :book="data" :expanded="isExpanded(data)"
                                        :menu-items="menuItems(data)"
                                        @toggle="toggleExpansion(data)" @play="actions.playQueue"
                                        @play-chapter="chapter => playChapter(data, chapter)"></audiobook-card>
                    </template>
                </p-column>
            </p-datatable>
            <p-datatable v-else :value="visibleBooks" data-key="path" paginator :row-class="rowClass"
                         v-model:first="first" v-model:rows="rows"
                         :rows-per-page-options="[25, 50, 100]"
                         v-model:expanded-rows="expandedRows"
                         class="audiobook-table" table-style="min-width: 52rem">
                <p-column field="status" header="Status">
                    <template #body="{data}">
                        <p-chip :label="{new: 'New', started: 'Started', completed: 'Completed'}[data.status]"
                                :icon="{new: 'pi pi-sparkles', started: 'pi pi-headphones', completed: 'pi pi-check-circle'}[data.status]"
                                class="audiobook-status" :class="'audiobook-status-' + data.status">
                        </p-chip>
                    </template>
                </p-column>
                <p-column field="title" header="Title" body-class="audiobook-title-cell">
                    <template #body="{data}">
                        <button class="audiobook-title" type="button" @click="toggleExpansion(data)"
                                :aria-expanded="Boolean(expandedRows[data.path])">
                            <span class="audiobook-title-text"><p-badge
                                v-if="isFresh(data.created_at)" severity="success"
                                class="freshness-badge" aria-label="Added within 24 hours"></p-badge>{{ data.title }}</span><i
                                :class="['pi', expandedRows[data.path] ? 'pi-chevron-down' : 'pi-chevron-right']"
                                class="audiobook-chevron" aria-hidden="true"></i>
                        </button>
                    </template>
                </p-column>
                <p-column field="author" header="Author"></p-column>
                <p-column field="created_at" header="Added">
                    <template #body="{data}">{{ formatAddedAge(data.created_at) }}</template>
                </p-column>
                <p-column field="chapter_count" header="Chapters"></p-column>
                <p-column field="duration_seconds" header="Duration">
                    <template #body="{data}">{{ formatDuration(data.duration_seconds) }}</template>
                </p-column>
                <p-column header-style="width: 6rem">
                    <template #body="{data}">
                        <span class="audiobook-actions">
                            <p-button variant="text" rounded
                                      aria-label="Play all chapters" @click="playAll(data)">
                                <template #icon="slotProps">
                                    <i :class="['pi pi-caret-right', slotProps.class]"></i>
                                </template>
                            </p-button>
                            <p-button icon="pi pi-ellipsis-v" variant="text" rounded
                                      aria-label="More actions" @click="toggleMenu($event, data)"></p-button>
                            <p-menu :ref="element => menus[data.path] = element" popup
                                    :model="menuItems(data)"></p-menu>
                        </span>
                    </template>
                </p-column>
                <template #expansion="{data}">
                    <div class="audiobook-details" :class="{'has-cover': data.cover_url && !failedCovers[data.cover_url]}">
                        <img v-if="data.cover_url && !failedCovers[data.cover_url]"
                             class="audiobook-cover" :src="data.cover_url" :alt="'Cover of ' + data.title"
                             loading="lazy" @error="failedCovers[data.cover_url] = true">
                        <audiobook-chapters :chapters="data.chapters"
                                            @play="chapter => playChapter(data, chapter)"></audiobook-chapters>
                    </div>
                </template>
            </p-datatable>
        </section>`,
};
