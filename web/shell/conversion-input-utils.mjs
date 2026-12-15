// A list of URLs is a batch; ordinary multiline prose stays a single conversion.
export function splitConversionInputs(input) {
    const text = input.trim();
    if (!text) return [];
    const lines = text.split(/[\r\n]+/).map(line => line.trim()).filter(Boolean);
    return lines.every(line => /^https?:\/\/\S+$/i.test(line)) ? lines : [text];
}

export async function enqueueConversionInputs(input, enqueue) {
    let queuedCount = 0;
    const failures = [];
    // Preserve FIFO input order, and do not let one rejected URL abort the batch.
    for (const element of splitConversionInputs(input)) {
        try {
            await enqueue(element);
            queuedCount += 1;
        } catch (error) {
            failures.push({element, error: error instanceof Error ? error.message : String(error)});
        }
    }
    return {queuedCount, failures};
}
