import {splitConversionInputs} from './conversion-input-utils.mjs';

// Clipboard access is optional; recheck eligibility after permission/read delays.
export async function fillInputFromClipboard(clipboard, canFill, setInput) {
    if (!canFill()) return;
    try {
        const text = (await clipboard?.readText?.())?.trim() || '';
        const inputs = splitConversionInputs(text);
        if (canFill() && inputs.length && inputs.every(input => /^https?:\/\/\S+$/i.test(input))) {
            setInput(text);
        }
    } catch (error) {
        // Unsupported or denied clipboard reads must not interrupt opening Add.
    }
}
