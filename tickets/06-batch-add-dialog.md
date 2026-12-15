# Upgrade Add content batch conversion

**Type:** AFK

## What to build

Move conversion into one responsive PrimeVue Dialog opened through Add. Keep a
single text/URL and file form, streamline common use, and support multiple
independent audiobook uploads.

## Acceptance criteria

- [ ] Fill the phone viewport and use a constrained centered Dialog on larger screens.
- [ ] Quietly read an HTTP(S) clipboard URL only when the text field is empty.
- [ ] Put model and voice controls in a collapsed advanced Accordion.
- [ ] Keep random voice as the default workflow.
- [ ] Create independent jobs for multiple files using shared advanced settings.
- [ ] Submit text only without files, and files only without text.
- [ ] Disable submission with no input; use a red disabled state for mixed text and files.
- [ ] Continue after individual upload failures and summarize queued and failed files.
- [ ] Close the Dialog and navigate to Jobs after successful submission.

## Blocked by

- [01 - Migrate dashboard shell to PrimeVue CDN](01-primevue-dashboard-shell.md)
