# DupeJanitor - notes for developers and Claude

- `app/rules.py` decides what is kept, suggested and refused, and has no I/O. `app/plex.py` is the only file that talks to Plex. `app/jobs.py` runs scans and deletions in the background. `app/main.py` is the web server.
- **Deletion rules live on the server** (`rules.refuse`), run on data freshly read from Plex. The page's checks are only a convenience. Never delete from scan results.
- plexapi reloads an item whenever a field is empty; `Plex._quiet` turns that off. Keep it, or big libraries get very slow.
- Every change goes through `X-DupeJanitor: 1`, which other websites can't send. Never add CORS headers.
- Text reaches the page through `h()` in `app.js`, never as HTML.
- The start command may not contain spaces or quotes inside a word (Unraid's Tailscale option re-splits it), and the container must start as root for that option; `start.sh` drops to PUID:PGID.
- Pushing `master` runs the tests, publishes the image, scans it and creates the release `build-N` with `unraid-template.xml`. Other branches and pull requests are only tested.
- `aquasecurity/trivy-action` stays pinned to a full commit SHA (its tags were rewritten to malware in March 2026).
- UI SDK (`@ui-sdk/web`) is an unmodified copy in `app/static/ui-sdk` plus `app/static/web.css`. To update, replace both and the version in `VERSION.txt`.
