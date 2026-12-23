"""Everything that talks to Plex. Items leave here as plain dicts; the token never does."""
import re
import threading
import time
from urllib.parse import quote

import requests
import urllib3
from plexapi.exceptions import BadRequest, NotFound, Unauthorized
from plexapi.server import PlexServer

import config
import rules

TYPES = {"movie": "movie", "show": "episode"}            # library type -> what is searched in it
BATCH = 50
MAX_THUMB = 5 * 1024 * 1024


class PlexError(Exception):
    """A problem worth showing to the user, already worded for them."""


def explain(e):
    if isinstance(e, PlexError):
        return str(e)
    if isinstance(e, Unauthorized):
        return "Plex refused the token. Check PLEX_TOKEN."
    if isinstance(e, requests.exceptions.SSLError):
        return "Plex's certificate was refused. Set BYPASS_SSL_VERIFY to 1 if you trust this server."
    if isinstance(e, requests.exceptions.Timeout):
        return "Plex took too long to answer. Try again, or raise PLEX_TIMEOUT."
    if isinstance(e, requests.exceptions.RequestException):
        return f"Can't reach Plex at {config.PLEX_URL}. Check PLEX_BASE_URL and that Plex is running."
    text = re.sub(r"X-Plex-Token=[^&\s]+", "X-Plex-Token=...", str(e) or type(e).__name__)
    if config.PLEX_TOKEN:
        text = text.replace(config.PLEX_TOKEN, "...")
    return text[:300]


class Plex:
    MAX_AGE = 60                                         # seconds before the server's details are read again

    def __init__(self):
        self._lock = threading.Lock()
        self._server = None
        self._at = 0
        self.thumbs = {}                                 # item id -> poster path on the Plex server

    def server(self, fresh=False):
        if not config.PLEX_URL or not config.PLEX_TOKEN:
            raise PlexError("Set PLEX_BASE_URL and PLEX_TOKEN on the container to connect to Plex.")
        with self._lock:
            if self._server is None or fresh or time.time() - self._at > self.MAX_AGE:
                session = requests.Session()
                if config.SKIP_TLS_CHECK:
                    session.verify = False
                    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
                self._server = PlexServer(config.PLEX_URL, config.PLEX_TOKEN, session=session,
                                          timeout=config.PLEX_TIMEOUT)
                self._at = time.time()
            return self._server

    def libraries(self, server=None):
        """Movie and TV libraries: [{id, name, type}]."""
        return [{"id": int(s.key), "name": s.title, "type": s.type}
                for s in (server or self.server()).library.sections() if s.type in TYPES]

    def chosen(self, settings, server=None):
        """(libraries to scan, names that don't exist). No names chosen means all of them."""
        found = self.libraries(server)
        names = {n.lower() for n in settings["libraries"]}
        if not names:
            return found, []
        have = {lib["name"].strip().lower() for lib in found}
        return ([lib for lib in found if lib["name"].strip().lower() in names],
                [n for n in settings["libraries"] if n.lower() not in have])

    def info(self, settings, fresh=False):
        try:
            server = self.server(fresh)
            found = self.libraries(server)
            _, missing = self.chosen(settings, server)
        except Exception as e:  # noqa: BLE001 - shown on the page
            return {"ok": False, "error": explain(e)}
        return {"ok": True, "name": server.friendlyName, "url": config.PLEX_WEB_URL + "/web/index.html",
                "delete_allowed": server.allowMediaDeletion is not False, "libraries": found, "missing": missing}

    # ---------------------------------------------------------------- scanning
    def scan(self, kind, settings, progress, stopped):
        """Every item with duplicates (or short files). Returns (items, problems)."""
        server = self.server(fresh=True)
        libraries, missing = self.chosen(settings, server)
        problems = [f"There is no movie or TV library called “{n}”." for n in missing]
        items = {}
        for lib in libraries:
            section = server.library.sectionByID(lib["id"])
            start = 0
            while not stopped():
                progress(f"Searching {lib['name']}", len(items), start)
                query = {"duplicate": True} if kind == "duplicates" else {}
                page = section.search(libtype=TYPES[lib["type"]], container_start=start,
                                      container_size=config.PAGE_SIZE, maxresults=config.PAGE_SIZE, **query)
                wanted = [i for i in map(self._quiet, page) if self._candidate(i, kind, settings)]
                for item in self._details(server, wanted, problems):
                    items[int(item.ratingKey)] = self._item(item, lib["name"], kind, server)
                start += len(page)
                if len(page) < config.PAGE_SIZE:
                    break
        return list(items.values()), problems

    @staticmethod
    def _quiet(item):
        item._autoReload = False                         # plexapi would send one more request per empty field
        return item

    @staticmethod
    def _candidate(item, kind, settings):
        if kind == "duplicates":
            return len(item.media) > 1
        limit = settings["sample_minutes"] * 60_000
        return any(not m.duration or m.duration < limit for m in item.media)

    def _details(self, server, found, problems):
        """Full details (streams, whether files exist) for many items per request."""
        for i in range(0, len(found), BATCH):
            batch = found[i:i + BATCH]
            try:
                yield from self._fetch(server, [int(x.ratingKey) for x in batch])
            except Unauthorized:
                raise
            except (BadRequest, NotFound):               # one bad item fails the batch: ask one by one
                for one in batch:
                    try:
                        yield from self._fetch(server, [int(one.ratingKey)])
                    except (BadRequest, NotFound):
                        problems.append(f"Plex couldn't give details for “{one.title}”, so it was skipped.")

    def _fetch(self, server, ids):
        key = f"/library/metadata/{','.join(map(str, ids))}?checkFiles=1"
        return [self._quiet(i) for i in server.fetchItems(key)]

    def _item(self, item, library, kind, server):
        key = int(item.ratingKey)
        episode = item.type == "episode"
        thumb = (getattr(item, "grandparentThumb", None) if episode else None) or item.thumb
        if thumb:
            self.thumbs[key] = thumb
        out = {
            "key": key, "kind": kind, "type": item.type, "library": library,
            "title": item.title or "Untitled", "year": item.year, "thumb": bool(thumb),
            "url": f"{config.PLEX_WEB_URL}/web/index.html#!/server/{server.machineIdentifier}"
                   f"/details?key={quote(f'/library/metadata/{key}', safe='')}",
            "versions": [self._version(m) for m in item.media],
        }
        if episode:
            season, number = item.parentIndex, item.index
            out["show"] = item.grandparentTitle or "Unknown show"
            out["episode"] = f"S{int(season):02d}E{int(number):02d}" if None not in (season, number) else ""
        else:
            out["edition"] = getattr(item, "editionTitle", None) or ""
        return out

    @staticmethod
    def _version(m):
        parts = m.parts
        video = [s for p in parts for s in p.videoStreams()]
        audio = [s for p in parts for s in p.audioStreams()]
        subs = [s for p in parts for s in p.subtitleStreams()]
        main = video[0] if video else None
        hdr = ""
        if main is not None:
            hdr = ("Dolby Vision" if main.DOVIPresent else
                   {"smpte2084": "HDR10", "arib-std-b67": "HLG"}.get(main.colorTrc or "", ""))
        rank, label = rules.resolution(m.videoResolution, m.width, m.height)
        gone = any(p.exists is False or p.accessible is False for p in parts)
        known = all(p.exists is not None for p in parts)

        def languages(streams):
            return sorted({s.language or s.languageCode for s in streams if s.language or s.languageCode})

        return {
            "id": m.id, "files": [p.file for p in parts if p.file], "size": sum(p.size or 0 for p in parts),
            "duration": m.duration, "width": m.width, "height": m.height, "res_rank": rank, "resolution": label,
            "hdr": hdr, "video_codec": m.videoCodec, "bitrate": m.bitrate, "container": m.container,
            "frame_rate": m.videoFrameRate, "audio_codec": m.audioCodec, "audio_channels": m.audioChannels,
            "audio_langs": languages(audio), "sub_langs": languages(subs), "optimized": bool(m.isOptimizedVersion),
            "available": False if gone else True if known else None,
        }

    # ---------------------------------------------------------------- one item
    def item(self, key, kind, settings):
        """One item as it is right now, or None when Plex no longer has it."""
        server = self.server()
        try:
            found = self._fetch(server, [key])
        except NotFound:
            return None
        if not found:
            return None
        item = found[0]
        libraries, _ = self.chosen(settings, server)
        lib = next((x for x in libraries if x["id"] == int(item.librarySectionID or -1)), None)
        if lib is None or item.type not in TYPES.values():
            raise PlexError("This item isn't in a library DupeJanitor is set to scan.")
        return self._item(item, lib["name"], kind, server)

    def delete(self, key, version):
        """Delete one version, then ask Plex whether it is really gone."""
        server = self.server()
        try:
            server.query(f"/library/metadata/{key}/media/{version}", method=server._session.delete)
        except NotFound:
            raise PlexError("Plex no longer has this version. Scan again.") from None
        except Unauthorized:
            raise
        except BadRequest as e:
            code = re.match(r"\((\d+)\)", str(e))
            raise PlexError("Plex refused to delete it" + (f" (error {code[1]})" if code else "") + ". Turn on "
                            "Settings > Library > “Allow media deletion” in Plex, and check that Plex may write to "
                            "the folder.") from None
        for wait in (0, 1, 2, 4):
            time.sleep(wait)
            try:
                left = self._fetch(server, [key])
            except NotFound:
                return
            if not left or all(m.id != version for m in left[0].media):
                return
        raise PlexError("Plex accepted the request but still lists the file. Check in Plex whether it was deleted.")

    def thumb(self, key):
        """(bytes, type) of a poster found by a scan, or None. Only paths Plex itself gave us are fetched."""
        path = self.thumbs.get(key)
        if not path or not path.startswith("/"):
            return None
        server = self.server()
        url = server.url(f"/photo/:/transcode?width=120&height=180&minSize=1&url={quote(path, safe='')}")
        with server._session.get(url, headers=server._headers(), timeout=20, stream=True) as r:
            kind = r.headers.get("Content-Type", "").split(";")[0].lower()
            if r.status_code != 200 or kind not in ("image/jpeg", "image/png", "image/webp"):
                return None
            data = r.raw.read(MAX_THUMB + 1, decode_content=True)
        return (data, kind) if len(data) <= MAX_THUMB else None
