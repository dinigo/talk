import {
    attachListeningHistory, formatAddedAge, formatDuration, isFresh, migrateLegacyPlayer,
    sortEpisodes, startPlaybackQueue,
} from './discovery-utils.mjs';
import {LIBRARY_ACTIONS} from '../shell/components.js';

const PREFERENCES_KEY = 'readify.podcast-discovery';
const LEGACY_PLAYER_STORAGE_KEY = 'readify.player';
const {computed, inject, reactive, ref, watch} = Vue;

function loadPreferences() {
    try {
        return JSON.parse(localStorage.getItem(PREFERENCES_KEY)) || {};
    } catch (error) {
        return {};
    }
}

export const PodcastDiscovery = {
    props: {section: {type: Object, required: true}},
    setup(props) {
        const actions = inject(LIBRARY_ACTIONS);
        const saved = loadPreferences();
        const search = ref(saved.search || '');
        const sources = ref(saved.sources || []);
        const status = ref(saved.status || 'all');
        const hidePlayed = ref(Boolean(saved.hidePlayed));
        const rows = ref(saved.rows || 25);
        const sortField = ref(saved.sortField || 'created_at');
        const sortOrder = ref(saved.sortOrder || -1);
        const listeningHistory = actions.listeningHistory;
        const first = ref(0);
        const menus = reactive({});
        const statusOptions = [
            {label: 'All statuses', value: 'all'},
            {label: 'Unplayed', value: 'unplayed'},
            {label: 'Played', value: 'played'},
        ];

        const episodes = computed(() => props.section.groups.flatMap(group =>
            group.items.map(item => ({
                ...item,
                title: item.title || item.name,
                source: item.source || group.name,
                groupName: group.name,
            }))));
        const episodesWithHistory = computed(() => episodes.value.map(episode =>
            attachListeningHistory(episode, listeningHistory.value)));
        const sourceOptions = computed(() => [...new Set(episodesWithHistory.value.map(item => item.source))]
            .sort().map(source => ({label: source, value: source})));
        const filteredEpisodes = computed(() => {
            const query = search.value.trim().toLocaleLowerCase();
            return episodesWithHistory.value.filter(item => {
                if (sources.value.length && !sources.value.includes(item.source)) return false;
                if (hidePlayed.value && item.played) return false;
                if (status.value === 'played' && !item.played) return false;
                if (status.value === 'unplayed' && item.played) return false;
                if (!query) return true;
                return [item.title, item.source, item.filename].some(value =>
                    value.toLocaleLowerCase().includes(query));
            });
        });
        const visibleEpisodes = computed(() =>
            sortEpisodes(filteredEpisodes.value, sortField.value, sortOrder.value));

        watch(episodes, currentEpisodes => {
            let legacyPlayer;
            try {
                legacyPlayer = JSON.parse(localStorage.getItem(LEGACY_PLAYER_STORAGE_KEY));
            } catch (error) {
                return;
            }
            const migrated = migrateLegacyPlayer(
                listeningHistory.value, legacyPlayer, currentEpisodes,
            );
            if (migrated === listeningHistory.value) return;
            actions.setListeningHistory(migrated);
            try {
                localStorage.removeItem(LEGACY_PLAYER_STORAGE_KEY);
            } catch (error) {
                console.warn('Could not migrate podcast listening history', error);
            }
        }, {immediate: true});

        watch([search, sources, status, hidePlayed, rows, sortField, sortOrder], () => {
            try {
                localStorage.setItem(PREFERENCES_KEY, JSON.stringify({
                    search: search.value,
                    sources: sources.value,
                    status: status.value,
                    hidePlayed: hidePlayed.value,
                    rows: rows.value,
                    sortField: sortField.value,
                    sortOrder: sortOrder.value,
                }));
            } catch (error) {
                console.warn('Could not save podcast discovery preferences', error);
            }
        }, {deep: true});

        function menuItems(item) {
            return [
                {
                    label: item.played ? 'Mark unplayed' : 'Mark played',
                    icon: item.played ? 'pi pi-circle' : 'pi pi-check-circle',
                    command: () => actions.setManualPlayed(
                        item.fingerprint_sha256, !item.played,
                    ),
                },
                {
                    label: 'Download',
                    icon: 'pi pi-download',
                    command: () => actions.download(item.path),
                },
                {
                    label: 'Copy link',
                    icon: 'pi pi-link',
                    command: () => actions.copyLink(item.path),
                },
                {
                    label: 'Delete',
                    icon: 'pi pi-trash',
                    command: () => actions.remove(item.path, item.title),
                },
            ];
        }

        function toggleMenu(event, item) {
            menus[item.path].toggle(event);
        }

        function playAll() {
            actions.playQueue(startPlaybackQueue(visibleEpisodes.value));
        }

        function rowClass(item) {
            return item.played ? 'played-episode' : '';
        }

        return {
            actions, search, sources, status, hidePlayed, rows, sortField, sortOrder, first,
            menus, menuItems, toggleMenu,
            statusOptions, sourceOptions, filteredEpisodes, visibleEpisodes, playAll, rowClass,
            formatAddedAge, formatDuration,
            isFresh,
        };
    },
    template: `
        <section id="podcasts" class="podcast-discovery" aria-label="Podcast discovery">
            <div class="podcast-discovery-heading">
                <span>Showing {{ filteredEpisodes.length }} episodes</span>
                <p-button label="Play All" icon="pi pi-caret-right" size="small" @click="playAll"></p-button>
            </div>
            <div class="podcast-filters">
                <p-icon-field class="podcast-search">
                    <p-input-icon class="pi pi-search"></p-input-icon>
                    <p-input-text v-model="search" type="search" fluid
                                  aria-label="Search podcasts"
                                  placeholder="Search podcasts"></p-input-text>
                </p-icon-field>
                <p-multiselect v-model="sources" :options="sourceOptions" option-label="label"
                               option-value="value" filter display="chip"
                               placeholder="All sources" aria-label="Filter sources"></p-multiselect>
                <p-select v-model="status" :options="statusOptions" option-label="label"
                          option-value="value" aria-label="Filter status"></p-select>
                <label class="hide-played">
                    <p-toggleswitch v-model="hidePlayed"></p-toggleswitch>
                    Hide played
                </label>
            </div>
            <p-datatable :value="visibleEpisodes" data-key="path" paginator :row-class="rowClass"
                         v-model:first="first" v-model:rows="rows"
                         :rows-per-page-options="[25, 50, 100]"
                         v-model:sort-field="sortField" v-model:sort-order="sortOrder"
                         size="small" class="podcast-table" table-style="min-width: 45rem">
                <p-column field="title" header="Title" sortable>
                    <template #body="{data}">
                        <div class="podcast-title-cell">
                            <div class="podcast-title-row">
                                <button class="podcast-title" type="button"
                                        :title="data.title"
                                        @click="actions.play(data, data.groupName)">
                                    <span><p-badge v-if="isFresh(data.created_at)" severity="success"
                                                   class="freshness-badge" aria-label="Added within 24 hours"></p-badge>{{ data.title }}</span>
                                </button>
                                <i v-if="data.metadata.warnings.length"
                                   class="pi pi-exclamation-triangle inline-metadata-warning"
                                   title="Metadata could not be read"
                                   aria-label="Metadata could not be read"></i>
                            </div>
                            <div class="podcast-mobile-meta">
                                <span class="podcast-meta-pill" :title="data.source">{{ data.source }}</span>
                                <span class="podcast-meta-pill">{{ formatAddedAge(data.created_at) }}</span>
                                <span class="podcast-meta-pill">{{ formatDuration(data.duration_seconds) }}</span>
                            </div>
                        </div>
                    </template>
                </p-column>
                <p-column field="source" header="Source / show" sortable></p-column>
                <p-column field="created_at" header="Added" sortable
                          header-class="podcast-added" body-class="podcast-added">
                    <template #body="{data}">{{ formatAddedAge(data.created_at) }}</template>
                </p-column>
                <p-column field="duration_seconds" header="Duration" sortable>
                    <template #body="{data}">{{ formatDuration(data.duration_seconds) }}</template>
                </p-column>
                <p-column header-style="width: 3rem" body-class="podcast-actions-cell">
                    <template #body="{data}">
                        <p-button icon="pi pi-ellipsis-v" variant="text" rounded size="small"
                                  aria-label="More actions" @click="toggleMenu($event, data)"></p-button>
                        <p-menu :ref="element => menus[data.path] = element" popup
                                :model="menuItems(data)"></p-menu>
                    </template>
                </p-column>
            </p-datatable>
        </section>`,
};
