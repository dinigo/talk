"""Public dashboard seam checks for shell, Add dialog, and Jobs workflow."""

from pathlib import Path
import re


PROJECT_ROOT = Path(__file__).parent.parent
ADD_CONTENT_DIALOG = PROJECT_ROOT / "web" / "shell" / "add-content-dialog.js"


def test_primevue_shell_uses_cdn_navigation_and_permanent_player_row():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    css = (PROJECT_ROOT / "web" / "app.css").read_text()

    assert "https://unpkg.com/vue@3.5.43/dist/vue.global.prod.js" in page
    assert "https://unpkg.com/primevue@4.5.5/umd/primevue.min.js" in page
    assert "https://unpkg.com/@primeuix/themes@2.0.3/umd/lara.js" in page
    assert "https://unpkg.com/primeicons@8.0.2/primeicons.css" in page
    assert 'content="no-store, no-cache, must-revalidate"' in page
    assert "family=Inter:wght@400;500;600;700" in page
    assert re.search(r'href="app\.css\?v=[^"]+"', page)
    assert re.search(r'src="app\.js\?v=[^"]+"', page)
    assert "theme: themeOptions" in (PROJECT_ROOT / "web" / "app.js").read_text()
    assert "pico" not in page.lower()
    for label in ("Podcasts", "Books", "Jobs", "Add"):
        assert f'aria-label="{label}' in page
    assert "<audio ref=\"playerEl\" controls" in page
    assert "html, body, #app {" in css
    assert "minmax(0, 1fr)" in css
    assert ".app-view {" in css
    assert "overflow: auto;" in css
    assert "scrollTo({top: 0})" in (PROJECT_ROOT / "web" / "app.js").read_text()
    assert "#playerBar {" in css
    assert "position: fixed;" not in css
    assert "position: sticky;" not in css
    assert "app-brand" not in page
    assert '<player-breadcrumb :current="current">' in page


def test_primevue_components_are_registered_with_template_tag_names():
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    for tag, component in (
        ("p-datatable", "DataTable"),
        ("p-multiselect", "MultiSelect"),
        ("p-toggleswitch", "ToggleSwitch"),
        ("p-input-text", "InputText"),
        ("p-textarea", "Textarea"),
        ("p-icon-field", "IconField"),
        ("p-input-icon", "InputIcon"),
        ("p-accordion-panel", "AccordionPanel"),
        ("p-tabs", "Tabs"),
        ("p-tab-list", "TabList"),
        ("p-tab", "Tab"),
        ("p-tab-panels", "TabPanels"),
        ("p-tab-panel", "TabPanel"),
        ("p-breadcrumb", "Breadcrumb"),
        ("p-chip", "Chip"),
        ("p-badge", "Badge"),
        ("p-overlay-badge", "OverlayBadge"),
    ):
        assert f"app.component('{tag}', PrimeVue.{component});" in app


def test_add_content_uses_responsive_dialog_and_mutually_exclusive_batch_inputs():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()
    dialog = ADD_CONTENT_DIALOG.read_text()
    css = (PROJECT_ROOT / "web" / "app.css").read_text()

    mount = re.search(r'<add-content-dialog\b[^>]*>', page)
    assert mount is not None
    for prop in ('v-model:visible="addDialogVisible"', ':voice-options="voiceOptions"',
                 ':intro-options="introOptions"', '@notify="notify"', '@converted="onConverted"'):
        assert prop in mount.group()
    assert ':models=' not in mount.group()
    assert 'for="model"' not in dialog
    assert 'modal header="Add content"' in dialog
    assert "@update:visible=\"$emit('update:visible', $event)\"" in dialog
    file_input = re.search(r'<input type="file"[^>]*>', dialog)
    assert file_input is not None
    assert " multiple" in file_input.group()
    assert ':aria-invalid="filesConflict"' in file_input.group()
    assert '<p-message v-if="mixedInput" severity="error"' in dialog
    assert ":severity=\"mixedInput ? 'danger' : undefined\"" in dialog
    assert ':disabled="submitDisabled"' in dialog
    assert "if ((!element && !files.length) || (element && files.length)) return;" in dialog
    assert "for (const file of files)" in dialog
    assert "failures.push(`${file.name}: ${err.message}`);" in dialog
    success = dialog.split("if (!failedInputs.length) {", 1)[1].split("}", 1)[0]
    assert "emit('update:visible', false);" in success
    assert "emit('converted');" in success
    converted = app.split("async function onConverted() {", 1)[1].split("}", 1)[0]
    assert "navigate('jobs');" in converted
    assert "await refreshDashboard();" in converted
    mobile_styles = css.split("@media (max-width: 640px) {", 1)[1]
    mobile_dialog = mobile_styles.split(".add-dialog {", 1)[1].split("}", 1)[0]
    assert "width: 100vw !important;" in mobile_dialog
    assert "height: 100dvh;" in mobile_dialog


def test_add_content_uses_native_compact_autoresize_and_safe_clipboard_prefill():
    app = (PROJECT_ROOT / "web" / "app.js").read_text()
    dialog = ADD_CONTENT_DIALOG.read_text()
    css = (PROJECT_ROOT / "web" / "app.css").read_text()

    textarea = re.search(r'<p-textarea\b[^>]*id="element"[^>]*>', dialog)
    assert textarea is not None
    assert 'v-model="form.element"' in textarea.group()
    assert 'auto-resize' in textarea.group()
    assert 'rows="2"' in textarea.group()
    assert 'aria-describedby="conversionInputHelp"' in textarea.group()
    assert "autoGrow" not in app + dialog
    assert "elementEl" not in app + dialog
    element_rules = re.search(r"#element\s*\{([^{}]*)\}", css)
    assert element_rules is not None
    assert "min-height" not in element_rules.group(1)
    opening = app.split("function openAddDialog() {", 1)[1].split("}", 1)[0]
    assert "addDialogVisible.value = true;" in opening
    prefill = dialog.split("watch(() => props.visible, async visible => {", 1)[1].split("\n        });", 1)[0]
    assert "if (!visible) return;" in prefill
    assert "fillInputFromClipboard(navigator.clipboard," in prefill
    assert "() => props.visible && !form.element.trim() && !selectedFiles.value.length" in prefill
    assert "text => { form.element = text; }" in prefill
    for block in (opening, prefill):
        assert "startConvert" not in block
        assert "api." not in block


def test_add_content_accepts_url_batches_without_splitting_multiline_prose():
    dialog = ADD_CONTENT_DIALOG.read_text()

    assert 'aria-describedby="conversionInputHelp"' in dialog
    assert "One URL per line" in dialog
    assert "Empty lines are ignored" in dialog
    assert "Other multiline text is converted as one item." in dialog
    assert "URLs ready to queue" in dialog
    assert "enqueueConversionInputs(element," in dialog
    assert "splitConversionInputs(form.element)" in dialog
    assert "Queue ${conversionInputs.value.length} URLs" in dialog
    assert "form.element = failedInputs.join('\\n');" in dialog
    assert "if (!failedInputs.length) {" in dialog


def test_jobs_are_one_ordered_list_with_count_and_completion_message():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    jobs = page.split('<section ref="jobsView"')[1].split("</section>")[0]
    assert jobs.count('<ul v-if="jobCount" class="job-list">') == 1
    assert jobs.index("<job-ongoing") < jobs.index("<job-queued") < jobs.index("<job-error")
    assert '<p-overlay-badge :value="jobCount"' in page
    assert "No active, queued, or failed jobs." in page
    assert '<p-message v-for="message in notifications"' in page
    assert ':life="message.life" closable' in page
    assert '@close="dismissNotification(message.id)"' in page
    assert '@life-end="dismissNotification(message.id)"' in page
    assert "'aria-live': message.live" in page
    assert "appendNotification(notifications.value, message" in app
    assert "PrimeVue.Toast" not in app
    assert "p-toast" not in page
    assert "showCompletion(job);" in app
    completion_block = app.split("function showCompletion")[1].split("function trackTransitions")[0]
    assert "notify(`Conversion complete:" in completion_block


def test_tabs_own_matching_panels_and_keep_add_as_a_separate_action():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    assert '<p-tabs class="app-tabs" :value="activeView" @update:value="navigate">' in page
    assert '<nav class="app-navigation" aria-label="Primary navigation">' in page
    assert '<p-tab-list aria-label="Library views">' in page
    assert '<p-tab-panels class="app-panels">' in page
    for view in ("podcasts", "audiobooks", "jobs"):
        assert f'<p-tab value="{view}"' in page
        assert f'<p-tab-panel value="{view}">' in page
    assert "v-show=\"activeView" not in page
    assert '<p-tab value="add"' not in page
    assert 'class="add-content-fab"' in page
    assert 'add-content-fab' not in page.split('<header class="app-header">')[1].split('</header>')[0]
    assert 'viewFromHash(window.location.hash)' in app
    assert "window.location.hash = view" in app
    assert "window.addEventListener('hashchange', onHashChange)" in app
    assert "window.removeEventListener('hashchange', onHashChange)" in app


def test_navigation_keeps_one_unconditional_audio_element_and_updates_player_library():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    assert page.count('<audio ref="playerEl"') == 1
    assert page.index("</p-tabs>") < page.index('<div id="playerBar"')
    player = page.split('<div id="playerBar"', 1)[1].split("</audio>", 1)[0]
    assert 'v-show="current"' in player
    assert "v-if" not in player.split('<div class="player-row">', 1)[0]
    navigation = app.split("function navigate(view)", 1)[1].split("function openAddDialog", 1)[0]
    for forbidden in ("player.play(", "player.restore(", ".pause(", ".src =", ".load("):
        assert forbidden not in navigation
    refresh = app.split("async function refreshDashboard()", 1)[1].split("onMounted(", 1)[0]
    restore = "player.restore(library, lastListenedSelection(library, listeningHistory.value))"
    assert refresh.index("player.updateLibrary(library)") < refresh.index(restore)
    assert re.search(r"import \{usePlayer\} from '\./player/player\.js(?:\?[^']+)?';", app)
    assert "(item, fallbackResume) => attachListeningHistory({" in app
    assert "fallbackResume !== undefined" in app
    assert "listeningHistory.value[item.fingerprint_sha256]?.resume ?? fallbackResume" in app


def test_library_tabs_show_fresh_counts_independently_of_table_filters():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()
    for count in ("newPodcastCount", "newBookCount"):
        assert f'<p-overlay-badge :value="{count}" severity="success" size="small"' in page
        assert f'hidden: !{count}' in page
    assert "countFreshItems(podcastSection.value, freshnessNow.value)" in app
    assert "countFreshItems(audiobookSection.value, freshnessNow.value)" in app
    assert "freshnessNow.value = new Date();" in app


def test_floating_add_is_one_action_outside_navigation_and_clear_of_the_player():
    page = (PROJECT_ROOT / "web" / "index.html").read_text()
    css = (PROJECT_ROOT / "web" / "app.css").read_text()
    content = page.split('<main class="app-content">')[1].split('</main>')[0]
    button = re.search(r'<p-button\b[^>]*class="add-content-fab"[^>]*>', content)
    assert button is not None
    for prop in ('icon="pi pi-plus"', 'rounded', 'raised', 'aria-label="Add content"',
                 '@click="openAddDialog"'):
        assert prop in button.group()
    assert 'label="Add"' not in button.group()
    assert page.count('class="add-content-fab"') == 1
    assert content.index('</p-tab-panels>') < content.index('class="add-content-fab"')
    main_styles = css.split('.app-content {')[1].split('}')[0]
    fab_styles = css.split('.add-content-fab {')[1].split('}')[0]
    assert 'position: relative;' in main_styles
    assert 'position: absolute;' in fab_styles
    assert 'safe-area-inset-bottom' in fab_styles
    assert 'width: 3.5rem;' in fab_styles
    assert css.count('padding-block-end: 5.5rem;') == 2
    assert '.tab-count > .p-badge[hidden] { display: none; }' in css
    assert 'flex-wrap: wrap' not in css.split('.app-navigation .p-tab {')[-1].split('}')[0]


def test_advanced_conversion_options_expose_audiobook_mode_and_intro_selection():
    dialog = ADD_CONTENT_DIALOG.read_text()

    advanced = dialog.split('<p-panel class="advanced-panel"', 1)[1].split("</p-panel>", 1)[0]
    mode = re.search(r'<p-select-button\b[^>]*>', advanced)
    assert mode is not None
    assert '<label id="modeLabel">Create</label>' in advanced
    assert 'v-model="form.mode"' in mode.group()
    assert ':options="modeOptions"' in mode.group()
    assert ':allow-empty="false"' in mode.group()
    assert 'aria-labelledby="modeLabel"' in mode.group()
    assert "label: 'Podcast', value: 'podcast'" in dialog
    assert "label: 'Audiobook', value: 'audiobook'" in dialog

    intro = re.search(r'<p-multiselect\b[^>]*input-id="intro"[^>]*>', advanced)
    assert intro is not None
    assert '<label for="intro">Intro</label>' in advanced
    assert ':model-value="form.intros"' in intro.group()
    assert ':options="introOptions"' in intro.group()
    assert '@update:model-value="setIntros"' in intro.group()
    assert 'aria-label="Intros"' in intro.group()
    assert ":placeholder=\"bookOptionsVisible ? 'None' : 'Random 🎲'\"" in intro.group()
    assert "Books alternate several clips by chapter; podcasts pick one." in dialog
    assert "intros: []," in dialog
    assert "const bookOptions = {kind: form.mode, intros: [...(form.intros || [])]};" in dialog
    assert "api.uploadConversion({file, voices, ...bookOptions})" in dialog
    assert "api.startConversion({element, voices, ...bookOptions})" in dialog


def test_advanced_dropdowns_can_shrink_inside_narrow_dialogs():
    dialog = ADD_CONTENT_DIALOG.read_text()
    css = (PROJECT_ROOT / "web" / "app.css").read_text()
    fields = css.split(".advanced-fields {", 1)[1].split("}", 1)[0]

    assert "grid-template-columns: minmax(0, 1fr);" in fields
    assert "min-width: 0;" in fields
    dropdowns = re.findall(r'<p-(?:select|multiselect)\b(?!-)[^>]*>', dialog)
    assert len(dropdowns) == 2
    for dropdown in dropdowns:
        assert " fluid " in dropdown
        assert 'overlay-class="add-select-overlay"' in dropdown
    overlay = css.split(".add-select-overlay {", 1)[1].split("}", 1)[0]
    assert "max-width: calc(100vw - 2rem);" in overlay
    options = css.split(".add-select-overlay .p-multiselect-option-label {", 1)[1].split("}", 1)[0]
    assert "min-width: 0;" in options
    assert "white-space: normal;" in options
    assert "overflow-wrap: anywhere;" in options


def test_add_voice_multiselect_supports_ordered_voices_and_empty_random_selection():
    dialog = ADD_CONTENT_DIALOG.read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    voice_select = re.search(r'<p-multiselect\b[^>]*input-id="voice"[^>]*></p-multiselect>', dialog)
    assert voice_select is not None
    assert ':model-value="form.voices"' in voice_select.group()
    assert ':options="voiceOptions"' in voice_select.group()
    assert '@update:model-value="setVoices"' in voice_select.group()
    assert 'placeholder="Random 🎲"' in voice_select.group()
    for prop in ('filter', 'display="chip"', 'show-clear', ':show-toggle-all="false"', 'aria-label="Voices"'):
        assert prop in voice_select.group()
    assert "voices: []" in dialog
    assert "form.voices = exclusiveSelection(value);" in dialog
    assert "if (last === 'none' || last === 'random') return [last];" in dialog
    assert "return picked.filter(name => name !== 'none' && name !== 'random');" in dialog
    assert "const voices = (form.voices || []).filter(name => name !== 'random');" in dialog
    assert 'api.uploadConversion({file, voices, ...bookOptions})' in dialog
    assert 'api.startConversion({element, voices, ...bookOptions})' in dialog
    assert 'Books alternate voices by chapter in selection order.' in dialog
    assert "voiceOptions.value = [{name: 'random', display: 'Random 🎲'}, ...voices];" in app


def test_advanced_panel_is_collapsible_and_uses_labeled_primevue_tooltips():
    dialog = ADD_CONTENT_DIALOG.read_text()
    app = (PROJECT_ROOT / "web" / "app.js").read_text()

    assert "app.component('p-panel', PrimeVue.Panel);" in app
    assert "app.directive('tooltip', PrimeVue.Tooltip);" in app
    panel = re.search(r'<p-panel\b[^>]*class="advanced-panel"[^>]*>(.*?)</p-panel>', dialog, re.DOTALL)
    assert panel is not None
    assert 'header="Advanced" toggleable collapsed' in panel.group()
    for help_text, label in (("VOICE_HELP", "About voice"), ("INTRO_HELP", "About intro")):
        button = re.search(rf'<p-button\b[^>]*v-tooltip\.top="{help_text}"[^>]*>', panel.group(1))
        assert button is not None
        assert 'type="button"' in button.group()
        assert 'icon="pi pi-info-circle"' in button.group()
        assert f'aria-label="{label}"' in button.group()


def test_completed_job_artifact_is_exposed_as_library_relative_path(tmp_path, monkeypatch):
    from src.web import web

    podcasts = tmp_path / "podcasts"
    audiobooks = tmp_path / "audiobooks"
    episode = podcasts / "Show" / "Episode.mp3"
    episode.parent.mkdir(parents=True)
    audiobooks.mkdir()
    episode.write_bytes(b"ID3")
    monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", podcasts)
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", audiobooks)

    assert web._library_path_for_artifact(str(episode)) == "podcasts/Show/Episode.mp3"
    assert web._library_path_for_artifact(str(tmp_path / "outside.mp3")) is None
