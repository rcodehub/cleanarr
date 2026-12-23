"""Environment settings (read once) and the settings changed in the web UI (settings.json)."""
import os

from store import read_json, write_json

APP_NAME = "DupeJanitor"
CONFIG_DIR = os.environ.get("CONFIG_DIR") or "/config"
BUILD = {"number": os.environ.get("BUILD_NUMBER") or "dev", "sha": (os.environ.get("BUILD_SHA") or "")[:7]}


def flag(name):
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def number(name, default, low, high):
    try:
        return max(low, min(high, int(os.environ.get(name) or default)))
    except ValueError:
        print(f"[config] {name} is not a whole number, using {default}", flush=True)
        return default


def _url(name):
    url = (os.environ.get(name) or "").strip().rstrip("/")
    return url if not url or "://" in url else "http://" + url


PLEX_URL = _url("PLEX_BASE_URL")
PLEX_WEB_URL = _url("PLEX_WEB_URL") or PLEX_URL          # what the browser opens, if it differs
PLEX_TOKEN = (os.environ.get("PLEX_TOKEN") or "").strip()
PLEX_TIMEOUT = number("PLEX_TIMEOUT", 120, 5, 7200)
PAGE_SIZE = number("PAGE_SIZE", 50, 5, 200)
SKIP_TLS_CHECK = flag("BYPASS_SSL_VERIFY")
DRY_RUN = flag("DRY_RUN")
DEBUG = flag("DEBUG")
ENV_LIBRARIES = [x.strip() for x in (os.environ.get("LIBRARY_NAMES") or "").split(";") if x.strip()]

# What decides which version is kept, most important first
RULES = ("resolution", "hdr", "codec", "bitrate", "channels", "largest", "smallest")
DEFAULTS = {
    "libraries": ENV_LIBRARIES,                          # empty = every movie and TV library
    "keep_order": ["resolution", "hdr", "bitrate", "largest"],
    "skip_folders": [],                                  # versions in here are never listed or deleted
    "sample_minutes": 5,
}
PATH = os.path.join(CONFIG_DIR, "settings.json")


def validate(data):
    """(clean settings, None) or (None, message)."""
    if not isinstance(data, dict):
        return None, "The settings must be a JSON object."
    out = dict(DEFAULTS)
    for key in ("libraries", "skip_folders"):
        if key in data:
            value = data[key]
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value) or len(value) > 200:
                return None, f"{key} must be a list of names."
            out[key] = list(dict.fromkeys(x.strip() for x in value if x.strip()))
    if any(f.strip("/\\") == "" for f in out["skip_folders"]):
        return None, "A folder to leave alone can't be the whole disk (/)."
    if "keep_order" in data:
        order = data["keep_order"]
        if not isinstance(order, list) or not order or any(r not in RULES for r in order):
            return None, "Choose at least one rule for which version to keep."
        out["keep_order"] = list(dict.fromkeys(order))
        if {"largest", "smallest"} <= set(order):
            return None, "Choose either the largest or the smallest file, not both."
    if "sample_minutes" in data:
        value = data["sample_minutes"]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 30:
            return None, "The sample length must be 1 to 30 minutes."
        out["sample_minutes"] = value
    return out, None


def load():
    saved = read_json(PATH, {})
    clean, error = validate(saved)
    if error:
        print(f"[config] settings.json ignored: {error}", flush=True)
    return clean or dict(DEFAULTS)


def save(data):
    clean, error = validate({**load(), **data} if isinstance(data, dict) else data)
    if not error:
        write_json(PATH, clean)
    return clean, error
