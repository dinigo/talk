function label(value) {
    return typeof value === 'string' ? value.trim() : '';
}

// Playback identities remain paths/folder names; these are display labels only.
export function buildPlayerBreadcrumbModel(current) {
    if (!current) return [];
    const labels = [
        label(current.groupName),
        label(current.title) || label(current.name),
    ].filter(Boolean);
    return [...new Set(labels)].map(label => ({label}));
}

export function measureLabelOverflow(viewportWidth, textWidth) {
    if (!Number.isFinite(viewportWidth) || !Number.isFinite(textWidth) || viewportWidth <= 0) {
        return 0;
    }
    // A pixel of tolerance avoids focus/animation flicker from rounded layout.
    const distance = Math.max(0, textWidth - viewportWidth);
    return distance > 1 ? distance : 0;
}
