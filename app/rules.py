"""Which version to keep, what to suggest deleting, and what needs a person to look. No I/O in here."""
import re

CODECS = {"av1": 4, "hevc": 3, "h265": 3, "vp9": 2, "h264": 1, "avc": 1}
HDR = {"Dolby Vision": 3, "HDR10": 2, "HLG": 1}
_MULTI = re.compile(r"s\d{1,3}[ ._-]?e\d{1,4}(?:[ ._-]*e\d{1,4}|-\d{1,3}(?!\w))", re.I)
_SAMPLE = re.compile(r"(?:^|[ ._\-/\\\[(])sample(?:$|[ ._\-/\\\])])", re.I)


def resolution(label, width, height):
    """(rank, text) from Plex's label, or from the picture size when Plex has no label.

    The width decides, because a wide film cropped to 1920x800 is still 1080p.
    """
    text = str(label or "").lower().rstrip("p")
    if text == "sd":
        return 480, "SD"
    if text == "4k":
        return 2160, "4K"
    if text == "8k":
        return 4320, "8K"
    if text == "2k":
        return 1440, "2K"
    if text.isdigit():
        return int(text), text + "p"
    for w, h, rank, name in ((7000, 4000, 4320, "8K"), (3200, 1800, 2160, "4K"), (2300, 1300, 1440, "1440p"),
                             (1700, 900, 1080, "1080p"), (1100, 650, 720, "720p"), (1, 1, 480, "SD")):
        if (width or 0) >= w or (height or 0) >= h:
            return rank, name
    return 0, ""


def score(v, order):
    """Bigger is better, compared rule by rule."""
    values = {
        "resolution": v["res_rank"],
        "hdr": HDR.get(v["hdr"], 0),
        "codec": CODECS.get((v["video_codec"] or "").lower(), 0),
        "bitrate": v["bitrate"] or 0,
        "channels": v["audio_channels"] or 0,
        "largest": v["size"] or 0,
        "smallest": -(v["size"] or 0) if v["size"] else float("-inf"),
    }
    # a full tie goes to the version Plex added first
    return [values[r] for r in order] + [-v["id"]]


def basename(path):
    return re.split(r"[/\\]", path)[-1].lower()


def in_folder(path, folders):
    norm = path.replace("\\", "/")
    return any(norm == f or norm.startswith(f + "/") for f in (x.replace("\\", "/").rstrip("/") for x in folders))


def skipped(v, folders):
    return any(in_folder(f, folders) for f in v["files"])


def usable(v):
    """Safe to rely on as the copy that stays: its files are there and it isn't Plex's own converted copy."""
    return v["available"] is not False and not v["optimized"] and bool(v["files"])


def shares_file(a, b):
    return bool(set(a["files"]) & set(b["files"]))


def looks_same(a, b):
    """Same name and size in two places is often one file that Plex sees through two folders."""
    return (bool(a["size"]) and a["size"] == b["size"]
            and [basename(f) for f in a["files"]] == [basename(f) for f in b["files"]])


def is_sample(v, minutes):
    """Short, or (when Plex doesn't know the length) named like a sample. An unknown length alone isn't enough."""
    if v["duration"]:
        return v["duration"] < minutes * 60_000
    return any(_SAMPLE.search(f) for f in v["files"])


def _pairs(versions):
    return [(a, b) for i, a in enumerate(versions) for b in versions[i + 1:]]


def warnings(versions, keep, shared_files=(), sample_minutes=0):
    out = []

    def add(code, text):
        out.append({"code": code, "text": text})

    if any(shares_file(a, b) for a, b in _pairs(versions)):
        add("same_file", "Plex lists the same file more than once. Deleting one entry deletes the only file.")
    elif any(looks_same(a, b) for a, b in _pairs(versions)):
        add("same_file", "Two versions have the same name and size, so they may be one file seen through two "
                         "folders. Check before deleting.")
    if any(_MULTI.search(basename(f)) or f in shared_files for v in versions for f in v["files"]):
        add("multi_episode", "A file here seems to hold more than one episode. Deleting it removes them all.")
    # next to a full version, a sample is expected to be shorter
    lengths = [v["duration"] for v in versions if v["duration"] and not is_sample(v, sample_minutes)]
    if lengths and max(lengths) - min(lengths) > max(120_000, max(lengths) * 0.05):
        add("runtime", "The versions have different lengths. They may be different cuts, or one may be incomplete.")
    if any(v["available"] is False for v in versions):
        add("missing", "Plex can't find the file of at least one version. Is a disk or share offline?")
    if any(not v["res_rank"] or not v["duration"] for v in versions):
        add("unknown", "Plex hasn't analyzed every version yet, so they can't be compared fairly.")
    if keep:
        lost = sorted({lang for v in versions if v is not keep for lang in v["audio_langs"]}
                      - set(keep["audio_langs"]))
        if lost and keep["audio_langs"]:
            add("audio", "The best version doesn't have this audio: " + ", ".join(lost) + ".")
    return out


def review(item, settings, shared_files=()):
    """The item as the page shows it, or None when nothing in it is left to decide."""
    # Plex's own converted copies ("optimized versions") were made on purpose, so they don't count as duplicates
    versions = [v for v in item["versions"] if not v["optimized"] and not skipped(v, settings["skip_folders"])]
    if item["kind"] == "samples":
        return _review_samples(item, versions, settings)
    if len(versions) < 2:
        return None
    good = [v for v in versions if usable(v)]
    minutes = settings["sample_minutes"]
    full = [v for v in good if not is_sample(v, minutes)]
    good = full or good                                  # a sample is never the version to keep
    keep = max(good, key=lambda v: score(v, settings["keep_order"])) if good else None
    notes = warnings(versions, keep, shared_files, minutes if full else 0)
    if not keep:
        notes.append({"code": "no_keeper", "text": "None of these versions is safe to keep on its own."})
    rest = [v for v in versions if v is not keep]
    return {**item, "versions": versions, "keep": keep["id"] if keep else None, "notes": notes,
            "suggest": [] if notes else [v["id"] for v in rest],
            "reclaim": sum(v["size"] or 0 for v in rest) if keep else 0}


def _review_samples(item, versions, settings):
    short = [v for v in versions if is_sample(v, settings["sample_minutes"])]
    if not short:
        return None
    ids = {v["id"] for v in short}
    others = [v for v in item["versions"] if v["id"] not in ids and usable(v)]
    notes = []
    if not others:
        notes.append({"code": "only_copy", "text": "This is all Plex has for this title. It may simply be short."})
    if any(shares_file(a, b) for a in short for b in others):
        notes.append({"code": "same_file", "text": "The sample and the full version are the same file."})
    if any(_MULTI.search(basename(f)) for v in short for f in v["files"]):
        notes.append({"code": "multi_episode", "text": "This file seems to hold more than one episode."})
    return {**item, "versions": short, "keep": None, "notes": notes, "suggest": [] if notes else sorted(ids),
            "reclaim": sum(v["size"] or 0 for v in short)}


def refuse(item, ids, settings):
    """Why these versions may not be deleted, or None. `item` must be fresh from Plex, not from an old scan."""
    versions = {v["id"]: v for v in item["versions"]}
    if not ids:
        return "Nothing was selected."
    if any(i not in versions for i in ids):
        return "Plex no longer has this version. Scan again."
    going = [versions[i] for i in ids]
    staying = [v for i, v in versions.items() if i not in ids]
    if any(skipped(v, settings["skip_folders"]) for v in going):
        return "The file is in a folder you chose to leave alone."
    if any(shares_file(a, b) for a in going for b in staying):
        return "The version you are keeping uses the same file, so it would be deleted too."
    if item["kind"] == "samples":
        if not all(is_sample(v, settings["sample_minutes"]) for v in going):
            return "This is no longer a sample. Scan again."
        return None
    if not any(usable(v) for v in staying):
        return "At least one working copy must stay."
    return None
