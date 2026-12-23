# Changelog

Newest first. The latest entries are copied into the Unraid template each time an image is published.

### 2026-12-23
- **DupeJanitor** is a rewritten and modernized fork of se1exin/Cleanarr, with a new page that also works on phones and in dark mode.
- **Safer deleting:** at least one working copy always stays, every deletion is checked against Plex before and after, and there is a dry run and a history.
- **Security:** optional sign-in, and other websites can no longer trigger deletions. The page that fetched any address on your network is gone, and the Plex token is never sent to the browser.
- **Fixed:** Samples never found anything, TV episodes were shown as movies, failed deletions were reported as done, and one failure left the page stuck on "Deleting items".
- **Large libraries:** scans run in the background with far fewer requests to Plex.
- **New:** choose the rules for which version to keep, folders to leave alone, warnings for titles that need a look, audio and subtitle details, search, filters and CSV export.
- The app no longer runs as root, and the image is available for ARM.
