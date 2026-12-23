"""Scans and deletions run in the background, one at a time, so no web request ever has to wait for Plex."""
import threading
import time
import traceback

import config
import rules
from plex import PlexError, explain


class Busy(Exception):
    pass


class Jobs:
    def __init__(self, plex, store):
        self.plex, self.store = plex, store
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.scans = {}                                  # kind -> {items, at, problems}
        self.state = {"id": 0, "running": False, "type": None}

    def snapshot(self):
        with self._lock:
            return {**self.state, "errors": list(self.state.get("errors", []))[-50:]}

    def _update(self, **values):
        with self._lock:
            self.state.update(values)

    def _start(self, kind, target, *args):
        with self._lock:
            if self.state["running"]:
                raise Busy("Something is already running. Wait for it to finish, or stop it.")
            self._stop.clear()
            self.state = {"id": self.state["id"] + 1, "running": True, "type": kind, "text": "Starting", "done": 0,
                          "total": 0, "errors": [], "error": None, "stopped": False, "started": time.time()}
        threading.Thread(target=self._run, args=(target, *args), daemon=True).start()

    def _run(self, target, *args):
        try:
            target(*args)
        except Exception as e:  # noqa: BLE001 - reported on the page
            if config.DEBUG and not isinstance(e, PlexError):
                traceback.print_exc()
            print(f"[job] failed: {explain(e)}", flush=True)
            self._update(error=explain(e))
        finally:
            self._update(running=False, stopped=self._stop.is_set(), finished=time.time())

    def stop(self):
        self._stop.set()

    # ---------------------------------------------------------------- scan
    def scan(self, kind):
        self._start("scan", self._scan, kind)

    def _scan(self, kind):
        def progress(text, found, checked):
            self._update(text=text, done=found, total=checked)

        items, problems = self.plex.scan(kind, config.load(), progress, self._stop.is_set)
        if self._stop.is_set():
            return                                       # keep the previous complete result
        items.sort(key=lambda i: ((i.get("show") or i["title"]).lower(), i.get("episode") or "", i["title"].lower()))
        with self._lock:
            self.scans[kind] = {"items": items, "at": time.time(), "problems": problems}
        print(f"[scan] {kind}: {len(items)} item(s)", flush=True)

    def items(self, kind):
        """The last scan judged by the current settings, or None before the first one."""
        with self._lock:
            scan = self.scans.get(kind)
            if not scan:
                return None
            raw, at, problems = list(scan["items"]), scan["at"], scan["problems"]
        settings = config.load()
        owners = {}
        for item in raw:
            for path in {f for v in item["versions"] for f in v["files"]}:
                owners[path] = owners.get(path, 0) + 1
        shared = {path for path, n in owners.items() if n > 1}
        out = [r for r in (rules.review(i, settings, shared) for i in raw) if r]
        for r in out:
            r["ignored"] = r["key"] in self.store.ignored
        return {"items": out, "at": at, "problems": problems}

    # ---------------------------------------------------------------- delete
    def delete(self, kind, wanted):
        """wanted: {item id: [version ids]}"""
        self._start("delete", self._delete, kind, wanted)

    def _delete(self, kind, wanted):
        settings = config.load()
        total = sum(len(v) for v in wanted.values())
        done = freed = deleted = 0
        self._update(total=total, freed=0, deleted=0, dry_run=config.DRY_RUN)
        for key, ids in wanted.items():
            if self._stop.is_set():
                break
            for size, error in self._delete_item(kind, key, ids, settings):
                done += 1
                if error:
                    with self._lock:
                        self.state["errors"].append(error)
                else:
                    deleted, freed = deleted + 1, freed + size
                self._update(done=done, deleted=deleted, freed=freed)

    def _delete_item(self, kind, key, ids, settings):
        """Yields (size, error) once for every version asked for."""
        name = f"item {key}"
        try:
            item = self.plex.item(key, kind, settings)
            if item is None:
                raise PlexError("Plex no longer has this title. Scan again.")
            name = " ".join(x for x in (item.get("show"), item.get("episode"), item["title"]) if x)
            self._update(text=f"Deleting from {name}")
            if key in self.store.ignored:
                raise PlexError("It is on the ignore list.")
            reason = rules.refuse(item, set(ids), settings)
            if reason:
                raise PlexError(reason)
        except Exception as e:  # noqa: BLE001 - one bad item must not stop the rest
            for _ in ids:
                yield 0, f"{name}: {explain(e)}"
            return
        versions = {v["id"]: v for v in item["versions"]}
        for n, version in enumerate(ids):
            v, error = versions[version], None
            if self._stop.is_set() and n:
                return
            try:
                if not config.DRY_RUN:
                    self.plex.delete(key, version)
                    self._forget(key, version)
            except Exception as e:  # noqa: BLE001
                error = explain(e)
            result = "failed" if error else "dry run" if config.DRY_RUN else "deleted"
            print(f"[delete] {result}: {'; '.join(v['files'])}" + (f" ({error})" if error else ""), flush=True)
            try:
                self.store.record({"result": result, "title": name, "library": item["library"], "files": v["files"],
                                   "size": v["size"], "error": error})
            except OSError as e:
                error = error or f"done, but the log could not be written: {e.strerror}"
            yield v["size"], f"{name}: {error}" if error else None

    def _forget(self, key, version):
        """Take a deleted version out of the scan results, so the page is right without a new scan."""
        with self._lock:
            for scan in self.scans.values():
                scan["items"] = [
                    i if i["key"] != key else {**i, "versions": [v for v in i["versions"] if v["id"] != version]}
                    for i in scan["items"]]
                scan["items"] = [i for i in scan["items"] if i["versions"]]
