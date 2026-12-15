// The pinned CDN bundles expose Lara on PrimeUIX.Themes and definePreset on
// PrimeVue (the standalone Lara bundle does not include the theme utilities).
const preset = PrimeVue.definePreset(PrimeUIX.Themes.Lara, {
    semantic: {
        focusRing: {
            width: '2px',
            style: 'solid',
            color: '{primary.color}',
            offset: '2px',
        },
        primary: {
            50: '{indigo.50}',
            100: '{indigo.100}',
            200: '{indigo.200}',
            300: '{indigo.300}',
            400: '{indigo.400}',
            500: '{indigo.500}',
            600: '{indigo.600}',
            700: '{indigo.700}',
            800: '{indigo.800}',
            900: '{indigo.900}',
            950: '{indigo.950}',
        },
    },
    components: {
        badge: {
            root: { borderRadius: '2rem' },
        },
        tabs: {
            tab: { padding: '0.875rem 1rem' },
            tabpanel: { padding: '0' },
            // Match Lara's scheme-specific hierarchy so these overrides win.
            colorScheme: {
                light: {
                    tablist: {
                        background: '{primary.50}',
                        borderColor: '{primary.100}',
                    },
                    tab: {
                        background: 'transparent',
                        hoverBackground: '{primary.100}',
                        activeBackground: '{primary.100}',
                    },
                },
            },
        },
        breadcrumb: {
            root: { padding: '0', background: 'transparent' },
        },
    },
});

export const themeOptions = {
    preset,
    options: {
        darkModeSelector: false,
        cssLayer: {
            name: 'primevue',
            order: 'reset, primevue, app',
        },
    },
};
