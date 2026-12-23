"""Files in the config folder: safe JSON reads/writes, the ignore list, space saved and the deletion log."""
import json
import os
import re
import tempfile
import threading
import time

HISTORY_KEEP = 5000


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        print(f"[store] could not read {path}: {e}", flush=True)
        if isinstance(e, ValueError):                    # damaged: keep it aside instead of overwriting it
            try:
                os.replace(path, f"{path}.damaged-{int(time.time())}")
            except OSError:
                pass
        return default


def write_json(path, data):
    """Write to a temporary file, then rename: a crash never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def item_id(key):
    """12 from 12, "12" or "/library/metadata/12" (the form the original Cleanarr stored)."""
    m = re.fullmatch(r"(?:/library/metadata/)?(\d+)", str(key))
    return int(m.group(1)) if m else None


class Store:
    def __init__(self, folder):
        self.path = os.path.join(folder, "state.json")
        self.history_path = os.path.join(folder, "history.jsonl")
        self.lock = threading.RLock()
        data = read_json(self.path, None)
        if not isinstance(data, dict):
            data = self._from_original(os.path.join(folder, "db.json"))
        ignored, saved = data.get("ignored"), data.get("saved")
        self.ignored = {i for i in map(item_id, ignored if isinstance(ignored, list) else []) if i is not None}
        self.saved = {str(k): int(v) for k, v in (saved if isinstance(saved, dict) else {}).items()
                      if isinstance(v, (int, float))}

    @staticmethod
    def _from_original(path):
        """Carry over the ignore list and space saved from the original Cleanarr's db.json (left untouched)."""
        if not os.path.exists(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            saved = (old.get("_default") or {}).get("1") or {}
            ignored = [r.get("key") for r in (old.get("ignored") or {}).values()]
        except (OSError, ValueError, AttributeError) as e:
            print(f"[store] db.json from the original Cleanarr could not be read: {e}", flush=True)
            return {}
        print(f"[store] carried over {len(ignored)} ignored item(s) from the original Cleanarr", flush=True)
        return {"saved": saved, "ignored": ignored}

    def _save(self):
        write_json(self.path, {"ignored": sorted(self.ignored), "saved": self.saved})

    def set_ignored(self, key, ignored):
        with self.lock:
            (self.ignored.add if ignored else self.ignored.discard)(key)
            self._save()

    def record(self, entry):
        """Add one line to the deletion log, and count the space if something was really deleted."""
        with self.lock:
            entry = {"time": int(time.time()), **entry}
            with open(self.history_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            if entry["result"] == "deleted":
                self.saved[entry["library"]] = self.saved.get(entry["library"], 0) + (entry["size"] or 0)
                self._save()

    def history(self, limit=HISTORY_KEEP):
        """Newest first. Trims the file once it holds twice what is kept."""
        with self.lock:
            try:
                with open(self.history_path, encoding="utf-8") as f:
                    lines = f.readlines()
            except OSError:
                return []
            if len(lines) > 2 * HISTORY_KEEP:
                lines = lines[-HISTORY_KEEP:]
                tmp = self.history_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(lines)
                os.replace(tmp, self.history_path)
        out = []
        for line in reversed(lines[-limit:]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
