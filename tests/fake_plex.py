"""A small stand-in for Plex Media Server: real HTTP, Plex's XML, just the parts DupeJanitor uses.

Run it alone for a demo server:  python3 tests/fake_plex.py 32499
"""
import re
import sys
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOKEN = "test-token"
GB = 1024 ** 3
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000002000000030802000000368849d60000001549444154789c63ec9ab282"
                    "8181818981810141010021e801cc938aa3050000000049454e44ae426082")


def version(id, file, size, minutes=100, res="1080", width=1920, height=1080, codec="h264", bitrate=8000, audio="ac3",
            channels=6, hdr="", langs=("English",), subs=(), exists=True, optimized=False):
    return dict(locals())


def movie(key, title, year, *versions, section=1):
    return {"key": key, "type": "movie", "title": title, "year": year, "section": section, "versions": list(versions)}


def episode(key, show, season, number, title, *versions, section=2):
    return {"key": key, "type": "episode", "title": title, "year": 2020, "section": section, "show": show,
            "season": season, "number": number, "versions": list(versions)}


class FakePlex:
    def __init__(self, items=(), sections=None, port=0):
        self.items = {i["key"]: i for i in items}
        self.sections = sections or [(1, "Movies", "movie"), (2, "TV Shows", "show"), (3, "Music", "artist")]
        self.requests, self.deleted = [], []
        self.allow_delete, self.fail_delete, self.ghost_delete = True, set(), False
        self.bad_keys = set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, status, data=b"", kind="text/xml"):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.handle(self, "GET")

            def do_DELETE(self):
                outer.handle(self, "DELETE")

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def start(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def handle(self, h, method):
        url = urlsplit(h.path)
        self.requests.append((method, h.path))
        if h.headers.get("X-Plex-Token") != TOKEN:
            return h._send(401)
        start, size = int(h.headers.get("X-Plex-Container-Start") or 0), int(h.headers.get("X-Plex-Container-Size") or 9999)
        if method == "DELETE":
            return h._send(self.delete(url.path))
        if url.path == "/photo/:/transcode":
            return h._send(200, PNG, "image/png")
        root = self.answer(url.path, parse_qs(url.query), start, size)
        return h._send(404) if root is None else h._send(200, ET.tostring(root))

    def delete(self, path):
        m = re.fullmatch(r"/library/metadata/(\d+)/media/(\d+)", path)
        item = m and self.items.get(int(m.group(1)))
        if not item:
            return 404
        if not self.allow_delete:
            return 403
        media = int(m.group(2))
        if media in self.fail_delete:
            return 500
        self.deleted.append((item["key"], media))
        if not self.ghost_delete:
            item["versions"] = [v for v in item["versions"] if v["id"] != media]
            if not item["versions"]:
                del self.items[item["key"]]
        return 200

    def answer(self, path, query, start, size):
        if path == "/":
            return ET.Element("MediaContainer", friendlyName="Tower", machineIdentifier="abc123", version="1.43.0",
                              allowMediaDeletion="1" if self.allow_delete else "0")
        if path == "/library":
            return ET.Element("MediaContainer", identifier="com.plexapp.plugins.library")
        if path == "/library/sections":
            root = ET.Element("MediaContainer", size=str(len(self.sections)))
            for key, title, kind in self.sections:
                ET.SubElement(root, "Directory", key=str(key), title=title, type=kind)
            return root
        m = re.fullmatch(r"/library/sections/(\d+)/(all|collections)", path)
        if m:
            section = int(m.group(1))
            if "includeMeta" in query:
                return self._meta(section) if m.group(2) == "all" else ET.Element("MediaContainer")
            found = [i for i in self.items.values() if i["section"] == section]
            if query.get("duplicate", query.get("episode.duplicate")) == ["1"]:
                found = [i for i in found if len(i["versions"]) > 1]
            root = ET.Element("MediaContainer", librarySectionID=str(section), totalSize=str(len(found)))
            for i in found[start:start + size]:
                self._item(root, i, False)
            return root
        m = re.fullmatch(r"/library/metadata/([\d,]+)", path)
        if m:
            keys = [int(k) for k in m.group(1).split(",")]
            found = [self.items[k] for k in keys if k in self.items]
            if not found or self.bad_keys & set(keys):
                return None
            root = ET.Element("MediaContainer", size=str(len(found)))
            for i in found:
                self._item(root, i, True).set("librarySectionID", str(i["section"]))
            return root
        return None

    def _meta(self, section):
        kind = next(k for s, _, k in self.sections if s == section)
        root = ET.Element("MediaContainer")
        meta = ET.SubElement(root, "Meta")
        for t in ("movie",) if kind == "movie" else ("show", "episode"):
            node = ET.SubElement(meta, "Type", type=t, title=t, key=f"/library/sections/{section}/all?type=1")
            prefix = "episode." if t == "episode" else ""
            if t != "show":
                ET.SubElement(node, "Field", key=prefix + "duplicate", title="Duplicate", type="boolean")
        ft = ET.SubElement(meta, "FieldType", type="boolean")
        ET.SubElement(ft, "Operator", key="=", title="is true")
        return root

    @staticmethod
    def _item(root, i, full):
        a = {"ratingKey": i["key"], "key": f"/library/metadata/{i['key']}", "type": i["type"], "title": i["title"],
             "year": i["year"], "thumb": f"/library/metadata/{i['key']}/thumb/1"}
        if i["type"] == "episode":
            a |= {"grandparentTitle": i["show"], "parentIndex": i["season"], "index": i["number"],
                  "grandparentThumb": "/library/metadata/9000/thumb/1"}
        node = ET.SubElement(root, "Video", {k: str(v) for k, v in a.items()})
        for v in i["versions"]:
            a = {"id": v["id"], "duration": v["minutes"] and int(v["minutes"] * 60000), "bitrate": v["bitrate"],
                 "width": v["width"], "height": v["height"], "audioChannels": v["channels"], "audioCodec": v["audio"],
                 "videoCodec": v["codec"], "videoResolution": v["res"], "container": v["file"].rsplit(".", 1)[-1],
                 "videoFrameRate": "24p", "proxyType": 42 if v["optimized"] else None}
            media = ET.SubElement(node, "Media", {k: str(x) for k, x in a.items() if x})
            a = {"id": v["id"] + 5000, "key": "/x", "file": v["file"], "size": v["size"]}
            if full and v["exists"] is not None:
                a |= {"exists": int(v["exists"]), "accessible": int(v["exists"])}
            part = ET.SubElement(media, "Part", {k: str(x) for k, x in a.items()})
            if full:
                video = {"id": "1", "streamType": "1", "codec": v["codec"]}
                if v["hdr"] == "dv":
                    video["DOVIPresent"] = "1"
                elif v["hdr"]:
                    video["colorTrc"] = v["hdr"]
                ET.SubElement(part, "Stream", video)
                for n, lang in enumerate(v["langs"]):
                    ET.SubElement(part, "Stream", id=str(10 + n), streamType="2", codec=v["audio"], language=lang)
                for n, lang in enumerate(v["subs"]):
                    ET.SubElement(part, "Stream", id=str(30 + n), streamType="3", codec="srt", language=lang)
        return node


def demo():
    m, t = "/media/movies", "/media/tv"
    items = [
        movie(101, "The Long Harbor", 2019,
              version(1, f"{m}/The Long Harbor (2019)/The Long Harbor (2019) 2160p.mkv", 52 * GB, 121, "4k", 3840, 1600,
                      "hevc", 58000, "truehd", 8, "smpte2084", ("English", "French"), ("English",)),
              version(2, f"{m}/The Long Harbor (2019)/The Long Harbor (2019) 1080p.mkv", 11 * GB, 121),
              version(3, f"{m}/The Long Harbor (2019)/The Long Harbor (2019) 720p.mp4", 4 * GB, 121, "720", 1280, 536,
                      bitrate=3500, audio="aac", channels=2)),
        movie(102, "Paper Lanterns", 2021,
              version(4, f"{m}/Paper Lanterns (2021)/Paper Lanterns 1080p.mkv", 9 * GB, 98),
              version(5, f"{m}/Paper Lanterns (2021)/Paper Lanterns Extended 1080p.mkv", 12 * GB, 127)),
        movie(103, "North of Winter", 2008,
              version(6, f"{m}/North of Winter (2008)/North of Winter.mkv", 8 * GB, 104, langs=("English", "Norwegian")),
              version(7, f"{m}/North of Winter (2008)/North of Winter 4K.mkv", 38 * GB, 104, "4k", 3840, 2160, "hevc", 45000,
                      hdr="dv")),
        movie(104, "Glass Orchard", 2015,
              version(8, f"{m}/Glass Orchard (2015)/Glass Orchard.mkv", 7 * GB, 91),
              version(9, "/media/new/Glass Orchard (2015)/Glass Orchard.mkv", 7 * GB, 91)),
        movie(105, "Quiet Engines", 1999,
              version(10, f"{m}/Quiet Engines (1999)/Quiet Engines.mkv", 10 * GB, 110),
              version(11, f"{m}/Quiet Engines (1999)/quiet.engines-sample.mkv", 60 * 1024 ** 2, 1)),
        movie(106, "Tiny Weather", 2022, version(12, f"{m}/Tiny Weather (2022)/Tiny Weather.mp4", 300 * 1024 ** 2, 4)),
    ]
    for n in range(1, 9):
        items.append(episode(200 + n, "Signal House", 1, n, f"Chapter {n}",
                             version(100 + 2 * n, f"{t}/Signal House/Season 01/Signal House - S01E{n:02d} - 1080p WEB.mkv",
                                     2 * GB + n * 10 ** 7, 48, codec="hevc", bitrate=6000),
                             version(101 + 2 * n, f"{t}/Signal House/Season 01/Signal House - S01E{n:02d} - 720p HDTV.mkv",
                                     1 * GB + n * 10 ** 7, 48, "720", 1280, 720, bitrate=3000)))
    items.append(episode(220, "Signal House", 2, 1, "Return, Part 1",
                         version(130, f"{t}/Signal House/Season 02/Signal House - S02E01-E02.mkv", 5 * GB, 95),
                         version(131, f"{t}/Signal House/Season 02/Signal House - S02E01.mkv", 2 * GB, 48)))
    return items


if __name__ == "__main__":
    server = FakePlex(demo(), port=int(sys.argv[1]) if len(sys.argv) > 1 else 32499)
    print(server.url, flush=True)
    server.http.serve_forever()
