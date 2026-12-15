import * as api from '../api/client.js';
import {enqueueConversionInputs, splitConversionInputs} from './conversion-input-utils.mjs';
import {fillInputFromClipboard} from './clipboard-input-utils.mjs';

const {computed, reactive, ref, useTemplateRef, watch} = Vue;

const VOICE_HELP = 'Books alternate voices by chapter in selection order. Text uses the first voice. Leave empty for Random.';
const INTRO_HELP = 'Adds a musical intro announcing the title. Books alternate several clips by chapter; podcasts pick one. Random picks any clip. Podcasts default to Random; choose None to skip.';

export const AddContentDialog = {
    props: {
        visible: {type: Boolean, default: false},
        voiceOptions: {type: Array, default: () => []},
        introOptions: {type: Array, default: () => []},
    },
    emits: ['update:visible', 'notify', 'converted'],
    setup(props, {emit}) {
        const form = reactive({
            element: '', mode: 'podcast', voices: [],
            intros: [],
        });
        const selectedFiles = ref([]);
        const converting = ref(false);
        const bookInput = useTemplateRef('book');

        // Exclusive options (None/Random) have no checkbox; picking one clears the rest,
        // and picking any other option clears them.
        const exclusiveSelection = value => {
            const picked = value || [];
            const last = picked[picked.length - 1];
            if (last === 'none' || last === 'random') return [last];
            return picked.filter(name => name !== 'none' && name !== 'random');
        };
        const setIntros = value => { form.intros = exclusiveSelection(value); };
        const setVoices = value => { form.voices = exclusiveSelection(value); };

        const hasText = computed(() => Boolean(form.element.trim()));
        const hasFiles = computed(() => selectedFiles.value.length > 0);
        const modeOptions = [
            {label: 'Podcast', value: 'podcast', icon: 'pi pi-microphone'},
            {label: 'Audiobook', value: 'audiobook', icon: 'pi pi-book'},
        ];
        const bookOptionsVisible = computed(() => form.mode === 'audiobook');
        const mixedInput = computed(() => hasText.value && hasFiles.value);
        // Files only convert as audiobooks, so a podcast selection conflicts with them.
        const filesConflict = computed(() => mixedInput.value || (hasFiles.value && form.mode === 'podcast'));
        const textConflict = computed(() => mixedInput.value);
        // The mode follows what was provided until the user picks one explicitly.
        watch([hasFiles, () => form.element], () => {
            if (hasFiles.value) form.mode = 'audiobook';
            else if (hasText.value) form.mode = /\.(epub|pdf|md|markdown)$/i.test(form.element.trim())
                ? 'audiobook' : 'podcast';
        });
        const conversionInputs = computed(() => splitConversionInputs(form.element));
        const submitDisabled = computed(() =>
            converting.value || filesConflict.value || (!hasText.value && !hasFiles.value));
        const submitLabel = computed(() => {
            if (filesConflict.value) return mixedInput.value ? 'Choose text or files' : 'Files need Audiobook';
            if (selectedFiles.value.length > 1) return `Queue ${selectedFiles.value.length} files`;
            if (conversionInputs.value.length > 1) return `Queue ${conversionInputs.value.length} URLs`;
            return 'Convert';
        });

        watch(() => props.visible, async visible => {
            if (!visible) return;
            await fillInputFromClipboard(navigator.clipboard,
                () => props.visible && !form.element.trim() && !selectedFiles.value.length,
                text => { form.element = text; });
        });

        function selectFiles(event) {
            selectedFiles.value = [...(event.target.files || [])];
        }

        async function startConvert() {
            const element = form.element.trim();
            const files = [...selectedFiles.value];
            if ((!element && !files.length) || (element && files.length)) return;

            converting.value = true;
            let queuedCount = 0;
            const failures = [];
            let failedInputs = [];
            try {
                const voices = (form.voices || []).filter(name => name !== 'random');
                const bookOptions = {kind: form.mode, intros: [...(form.intros || [])]};
                if (files.length) {
                    for (const file of files) {
                        try {
                            await api.uploadConversion({file, voices, ...bookOptions});
                            queuedCount += 1;
                        } catch (err) {
                            failures.push(`${file.name}: ${err.message}`);
                        }
                    }
                } else {
                    const result = await enqueueConversionInputs(element,
                        element => api.startConversion({element, voices, ...bookOptions}));
                    queuedCount = result.queuedCount;
                    failedInputs = result.failures.map(failure => failure.element);
                    failures.push(...result.failures.map(failure => `${failure.element}: ${failure.error}`));
                }

                const summary = `${queuedCount} queued${failures.length
                    ? `, ${failures.length} failed: ${failures.join('; ')}` : ''}.`;
                emit('notify', summary, {severity: failures.length ? 'warn' : 'success', duration: 7000});
                if (queuedCount) {
                    form.element = failedInputs.join('\n');
                    selectedFiles.value = [];
                    if (bookInput.value) bookInput.value.value = '';
                    if (!failedInputs.length) {
                        emit('update:visible', false);
                        emit('converted');
                    }
                }
            } catch (err) {
                emit('notify', `Conversion failed to start: ${err.message}`, {severity: 'error'});
            } finally {
                converting.value = false;
            }
        }

        return {
            form, selectedFiles, converting, modeOptions, bookOptionsVisible, mixedInput, filesConflict,
            textConflict, conversionInputs, submitDisabled, submitLabel, setIntros, setVoices,
            selectFiles, startConvert, VOICE_HELP, INTRO_HELP,
        };
    },
    template: `
    <p-dialog :visible="visible" @update:visible="$emit('update:visible', $event)" modal header="Add content"
              class="add-dialog" :style="{width: '42rem'}">
        <form id="streamForm" @submit.prevent="startConvert">
            <p-float-label variant="on">
                <p-textarea id="element" v-model="form.element" auto-resize rows="2" fluid :invalid="textConflict"
                            aria-describedby="conversionInputHelp"></p-textarea>
                <label for="element">Paste links or text to convert</label>
            </p-float-label>
            <small id="conversionInputHelp">One URL per line to queue a batch. Empty lines are ignored.
                Other multiline text is converted as one item.</small>
            <small v-if="conversionInputs.length > 1" role="status">{{ conversionInputs.length }} URLs ready to queue</small>

            <label for="book">Or upload EPUB, PDF or Markdown files</label>
            <input type="file" id="book" ref="book" class="p-inputtext p-component" :class="{'p-invalid': filesConflict}"
                   :aria-invalid="filesConflict" multiple
                   accept=".epub,.pdf,.md,.markdown,application/epub+zip,application/pdf,text/markdown"
                   @change="selectFiles">
            <small v-if="selectedFiles.length">{{ selectedFiles.length }} file(s) selected</small>

            <p-message v-if="mixedInput" severity="error" :closable="false">
                Submit text or files, not both.
            </p-message>

            <p-panel class="advanced-panel" header="Advanced" toggleable collapsed>
                <div class="advanced-fields">
                    <label id="modeLabel">Create</label>
                    <p-select-button v-model="form.mode" :options="modeOptions" option-label="label"
                                     option-value="value" :allow-empty="false" aria-labelledby="modeLabel">
                        <template #option="{option}">
                            <i :class="option.icon"></i> <span>{{ option.label }}</span>
                        </template>
                    </p-select-button>
                    <div class="label-row">
                        <label for="voice">Voice</label>
                        <p-button v-tooltip.top="VOICE_HELP" type="button" icon="pi pi-info-circle"
                                  text rounded severity="secondary" aria-label="About voice"></p-button>
                    </div>
                    <p-multiselect input-id="voice" fluid :model-value="form.voices" :options="voiceOptions"
                                   @update:model-value="setVoices"
                                   option-label="display" option-value="name" placeholder="Random 🎲"
                                   filter display="chip" show-clear :show-toggle-all="false"
                                   aria-label="Voices" overlay-class="add-select-overlay"></p-multiselect>
                    <div class="book-options">
                        <div class="label-row">
                            <label for="intro">Intro</label>
                            <p-button v-tooltip.top="INTRO_HELP" type="button" icon="pi pi-info-circle"
                                      text rounded severity="secondary" aria-label="About intro"></p-button>
                        </div>
                        <p-multiselect input-id="intro" fluid :model-value="form.intros" :options="introOptions"
                                       @update:model-value="setIntros"
                                       option-label="display" option-value="name"
                                       :placeholder="bookOptionsVisible ? 'None' : 'Random 🎲'"
                                       display="chip" :show-toggle-all="false"
                                       aria-label="Intros" overlay-class="add-select-overlay"></p-multiselect>
                    </div>
                </div>
            </p-panel>

            <p-button type="submit" icon="pi pi-download" :label="submitLabel"
                      :severity="mixedInput ? 'danger' : undefined"
                      :disabled="submitDisabled" :loading="converting"></p-button>
        </form>
    </p-dialog>`,
};
