// Thin wrappers over the backend API. Every call either resolves with parsed
// JSON or throws an Error carrying the server-provided `detail` when present.

async function failure(response) {
    let detail = `server returned ${response.status}`;
    try {
        const payload = await response.json();
        if (payload && payload.detail) detail = payload.detail;
    } catch (err) { /* non-JSON error body */ }
    return new Error(detail);
}

async function request(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) throw await failure(response);
    return response;
}

export async function fetchConfig() {
    return (await request('/config')).json();
}

export async function fetchDashboard() {
    return (await request('/dashboard')).json();
}

export async function startConversion({element, model, voice = '', voices = [], random_voice_per_chapter = false, intros = [], kind}) {
    // Pasted text can be arbitrarily large, so it travels in the body, not the URL.
    await request('/convert/start', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            element, model, voice, voices: voices || [], random_voice_per_chapter,
            intros: intros || [], ...(kind ? {kind} : {}),
        }),
    });
}

export async function uploadConversion({file, model, voice = '', voices = [], random_voice_per_chapter = false, intros = []}) {
    const body = new FormData();
    body.append('file', file);
    if (model !== undefined) body.append('model', model);
    body.append('voice', voice);
    for (const name of voices || []) body.append('voices', name);
    body.append('random_voice_per_chapter', String(random_voice_per_chapter));
    for (const name of intros || []) body.append('intros', name);
    await request('/convert/upload', {method: 'POST', body});
}

export async function deleteJob(jobId) {
    await request(`/convert/jobs/${encodeURIComponent(jobId)}`, {method: 'DELETE'});
}

export async function cancelJob(jobId) {
    return (await request(`/convert/jobs/${encodeURIComponent(jobId)}/cancel`, {
        method: 'POST',
    })).json();
}

export async function deleteLibraryItem(path) {
    await request(`/library/item?path=${encodeURIComponent(path)}`, {method: 'DELETE'});
}

export function libraryDownloadUrl(path) {
    return `/library/download?path=${encodeURIComponent(path)}`;
}

let publicBaseUrl = '';

export async function loadPublicBaseUrl() {
    try {
        publicBaseUrl = ((await (await request('/public-url')).json()).url || '');
    } catch (err) { /* fall back to browser origin */ }
}

export function absoluteLibraryUrl(path) {
    const base = publicBaseUrl || window.location.href;
    return new URL(libraryDownloadUrl(path), base).href;
}
