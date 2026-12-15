import {buildPlayerBreadcrumbModel, measureLabelOverflow} from './breadcrumb-utils.mjs';

const {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} = Vue;

export const OverflowLabel = {
    props: {label: {type: String, required: true}},
    setup(props) {
        const viewport = ref(null);
        const text = ref(null);
        const distance = ref(0);
        let observer;
        let disposed = false;

        function measure() {
            if (disposed) return;
            distance.value = measureLabelOverflow(
                viewport.value?.clientWidth, text.value?.scrollWidth,
            );
        }

        onMounted(() => {
            if (typeof ResizeObserver !== 'undefined') {
                observer = new ResizeObserver(measure);
                observer.observe(viewport.value);
                observer.observe(text.value);
            } else {
                window.addEventListener('resize', measure);
            }
            measure();
        });
        watch(() => props.label, async () => {
            distance.value = 0;
            await nextTick();
            measure();
        }, {flush: 'post'});
        onBeforeUnmount(() => {
            disposed = true;
            observer?.disconnect();
            window.removeEventListener('resize', measure);
        });

        const overflowing = computed(() => distance.value > 0);
        const marqueeStyle = computed(() => ({'--marquee-distance': `${-distance.value}px`}));
        return {viewport, text, overflowing, marqueeStyle};
    },
    template: `
        <span ref="viewport" class="breadcrumb-item-label"
              :class="{'is-overflowing': overflowing}" :style="marqueeStyle"
              :tabindex="overflowing ? 0 : null" :title="label">
            <span ref="text" class="breadcrumb-label-text">{{ label }}</span>
        </span>
    `,
};

export const PlayerBreadcrumb = {
    components: {OverflowLabel},
    props: {current: {type: Object, default: null}},
    setup(props) {
        const model = computed(() => buildPlayerBreadcrumbModel(props.current));
        return {model};
    },
    template: `
        <p-breadcrumb class="player-breadcrumb" :model="model"
                      role="group" aria-label="Currently playing">
            <template #item="{item}">
                <overflow-label :label="item.label"></overflow-label>
            </template>
        </p-breadcrumb>
    `,
};
