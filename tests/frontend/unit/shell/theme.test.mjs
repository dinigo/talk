import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';

const source = await readFile(new URL('../../../../web/shell/theme.js', import.meta.url), 'utf8');
const css = await readFile(new URL('../../../../web/app.css', import.meta.url), 'utf8');
const page = await readFile(new URL('../../../../web/index.html', import.meta.url), 'utf8');

test('theme customizes Lara via the PrimeVue UMD utility and exports styled options', () => {
    const lara = {name: 'Lara'};
    let base;
    let overrides;
    const context = vm.createContext({
        PrimeUIX: {Themes: {Lara: lara}},
        PrimeVue: {definePreset: (preset, tokens) => {
            base = preset;
            overrides = tokens;
            return {base: preset, tokens};
        }},
    });
    vm.runInContext(source.replace('export const themeOptions', 'globalThis.themeOptions'), context);
    assert.equal(base, lara);
    for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
        assert.equal(overrides.semantic.primary[shade], `{indigo.${shade}}`);
    }
    assert.equal(overrides.components.tabs.colorScheme.light.tablist.background, '{primary.50}');
    assert.equal(overrides.components.tabs.colorScheme.light.tablist.borderColor, '{primary.100}');
    assert.equal(overrides.components.tabs.colorScheme.light.tab.background, 'transparent');
    assert.equal(overrides.components.tabs.colorScheme.light.tab.hoverBackground, '{primary.100}');
    assert.equal(overrides.components.tabs.colorScheme.light.tab.activeBackground, '{primary.100}');
    assert.equal(overrides.components.tabs.tabpanel.padding, '0');
    assert.equal(overrides.components.breadcrumb.root.padding, '0');
    assert.equal(overrides.components.badge.root.borderRadius, '2rem');
    assert.equal(overrides.semantic.focusRing.width, '2px');
    assert.equal(context.themeOptions.options.darkModeSelector, false);
    assert.equal(context.themeOptions.options.cssLayer.name, 'primevue');
    assert.equal(context.themeOptions.options.cssLayer.order, 'reset, primevue, app');
});

test('content FAB uses Lara severity instead of custom color overrides', () => {
    assert.match(page, /<p-button\b[^>]*class="add-content-fab"[^>]*severity="warn"/);
    assert.doesNotMatch(css, /--p-button-primary-|--p-accent-/);
    assert.doesNotMatch(source, /\baccent:/);
});

test('navigation and player share a tinted surface with shadows facing the neutral content', () => {
    for (const [selector, edge, offset] of [
        ['.app-header', 'bottom', '3px'],
        ['#playerBar', 'top', '-3px'],
    ]) {
        const rules = css.slice(css.indexOf(`${selector} {`)).split('}')[0];
        assert.ok(rules.includes('background: var(--p-primary-50);'));
        assert.ok(rules.includes(`border-${edge}: 1px solid var(--p-primary-100);`));
        assert.ok(rules.includes(`box-shadow: 0 ${offset} 12px -4px color-mix(`));
        assert.ok(rules.includes('position: relative;'));
        assert.match(rules, /z-index: \d+;/);
    }
    assert.match(css, /body\s*\{[^}]*background: var\(--p-content-background\);/);
});

test('layout layers leave inactive panel visibility to PrimeVue and preserve narrow dialogs', () => {
    assert.match(css, /^@layer reset, primevue, app;/);
    assert.match(css, /@layer reset\s*\{/);
    assert.match(css, /@layer app\s*\{/);
    assert.match(css, /#app\s*\{[^}]*grid-template-rows: minmax\(0, 1fr\) auto;/);
    assert.match(css, /\.app-tabs\s*\{[^}]*grid-template-rows: auto auto minmax\(0, 1fr\);/);
    assert.doesNotMatch(css, /\.p-tabpanel\s*\{[^}]*display\s*:/);
    assert.match(css, /\.app-view\s*\{[^}]*overflow: auto;/);
    assert.match(css, /\.add-dialog\s*\{[^}]*width: 100vw !important;/);
    assert.match(css, /\.p-multiselect-chip \.p-chip-label\s*\{[^}]*overflow-wrap: anywhere;/);
    assert.doesNotMatch(css, /\.option-(help|info|tooltip)/);
    assert.match(css, /\.audiobook-summary\s*\{[^}]*grid-template-columns: 8rem minmax\(0, 1fr\);/);
    assert.doesNotMatch(css, /freshness-dot|app-brand|\.p-toast|nav a/);
});

test('notifications wrap inline and breadcrumb motion requires overflow and respects reduced motion', () => {
    assert.match(css, /\.notification-region\s*\{[^}]*max-height: 25dvh;[^}]*overflow: auto;/);
    assert.match(css, /\.app-notification \.p-message-text\s*\{[^}]*overflow-wrap: anywhere;/);
    assert.match(css, /\.p-breadcrumb-item\s*\{[^}]*min-width: 0;/);
    assert.match(css, /\.p-breadcrumb-separator\s*\{[^}]*flex: 0 0 auto;/);
    assert.match(css, /\.breadcrumb-item-label\.is-overflowing \.breadcrumb-label-text\s*\{[^}]*animation: breadcrumb-marquee/);
    assert.doesNotMatch(css, /is-overflowing:(hover|focus-within)/);
    assert.match(css, /@keyframes breadcrumb-marquee/);
    assert.match(css, /translateX\(var\(--marquee-distance, 0px\)\)/);
    assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]*animation: none;/);
    assert.doesNotMatch(css, /\.app-header nav span[^}]*display: none/);
});
