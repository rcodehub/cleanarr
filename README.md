# DupeJanitor

Finds movies and episodes that Plex has more than one version of, suggests which one to keep, and deletes the rest through Plex. It also finds leftover sample files.

![The duplicates list, with a suggested version to keep for each title](screenshots/duplicates.png)

This is a modernized fork of [se1exin/Cleanarr](https://github.com/se1exin/Cleanarr). The code was rewritten by AI (Claude) and is tested against a simulated Plex server. Deleting is permanent, so start with the dry run and check the results yourself.

## Before you start

1. In Plex, turn on **Settings > Library > Allow media deletion**.
2. Find your [Plex token](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/).

DupeJanitor only talks to Plex, so it needs no access to your media folders.

## Install

**Unraid:** use the template [`dupejanitor.xml`](dupejanitor.xml).

**Docker Compose:** see [`docker-compose.yml`](docker-compose.yml).

**Docker:**

```shell
docker run -d --name dupejanitor -p 5000:8080 -v /path/to/config:/config \
  -e PLEX_BASE_URL=http://192.168.1.100:32400 -e PLEX_TOKEN=your-token \
  -e UI_PASSWORD=choose-a-password -e DRY_RUN=1 \
  ghcr.io/rcodehub/dupejanitor:latest
```

Then open `http://your-server:5000`. When the results look right, set `DRY_RUN` to `0`.

| Variable | What it does |
| --- | --- |
| `PLEX_BASE_URL` | **Required.** Address of your Plex server, such as `http://192.168.1.100:32400`. |
| `PLEX_TOKEN` | **Required.** Your Plex token. |
| `UI_PASSWORD` | Password for the web page. Without one, anyone on your network can delete media. |
| `UI_USERNAME` | Sign-in name. Default `admin`. |
| `DRY_RUN` | `1` logs what would be deleted and deletes nothing. Default `0`. |
| `LIBRARY_NAMES` | Libraries to scan, separated by `;`. Default: every movie and TV library. The Settings page overrides this. |
| `PUID`, `PGID` | User and group the app runs as. Default `99` and `100`. |
| `PLEX_WEB_URL` | Address your browser uses for Plex, if it differs from `PLEX_BASE_URL`. |
| `BYPASS_SSL_VERIFY` | `1` accepts any certificate from Plex. |
| `ALLOWED_HOSTS` | Domain names that may be used without `UI_PASSWORD`, for example behind a proxy with its own sign-in. |
| `PAGE_SIZE` | Titles asked for per request, 5 to 200. Default `50`. Lower it if Plex times out. |
| `PLEX_TIMEOUT` | Seconds to wait for Plex. Default `120`. |
| `PORT` | Port inside the container. Default `8080`. |
| `DEBUG` | `1` logs more detail. |

## How it decides

You choose the rules under **Settings**. By default the best version has the highest resolution, then HDR, then bitrate, then size.

A title is only suggested for deletion when nothing about it looks odd. These need you to look first:

- the versions have different lengths, so they may be different cuts
- two versions may be the same file seen through two folders
- a file seems to hold more than one episode
- the best version lacks an audio language that another one has
- Plex can't find a file, or hasn't analyzed it yet

Before every deletion, DupeJanitor asks Plex for the current state and refuses if no working version would be left. Samples are the exception: you can delete one that is a title's only file, but it is never suggested. Afterwards it checks that Plex really removed the file. Everything is listed under **History**.

## Coming from the original Cleanarr

- Point `/config` at the same folder. Your ignore list and space saved are carried over, and `db.json` isn't changed.
- The port inside the container is now `8080`, not `80`.
- All movie and TV libraries are scanned by default, not only one called "Movies".
- The terminal version (`cli.py`) is gone.

## Development

```shell
pip install -r requirements.txt
for t in tests/test_*.py; do python3 "$t"; done

# a demo with invented films and no real Plex
python3 tests/fake_plex.py 32499 &
cd app && CONFIG_DIR=/tmp/dupejanitor PLEX_BASE_URL=http://127.0.0.1:32499 PLEX_TOKEN=test-token \
  waitress-serve --listen=127.0.0.1:8080 main:app
```

## Credits

Original by [se1exin](https://github.com/se1exin/Cleanarr) and contributors. Uses [python-plexapi](https://github.com/pushingkarmaorg/python-plexapi), [Flask](https://flask.palletsprojects.com/) and UI SDK (`@ui-sdk/web`, Apache-2.0, in `app/static/ui-sdk`).

MIT, see [LICENSE.md](LICENSE.md).
