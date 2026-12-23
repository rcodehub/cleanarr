"""Loads the app with a clean environment and an empty config folder. Import this before any app module."""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "tests")]
CONFIG = os.environ["CONFIG_DIR"] = tempfile.mkdtemp(prefix="dupejanitor-test-")
for name in ("UI_PASSWORD", "UI_USERNAME", "LIBRARY_NAMES", "DRY_RUN", "PLEX_WEB_URL", "ALLOWED_HOSTS", "DEBUG"):
    os.environ.pop(name, None)
os.environ["PLEX_TOKEN"] = "test-token"


def wait(jobs, seconds=20):
    end = time.time() + seconds
    while jobs.snapshot()["running"]:
        if time.time() > end:
            raise AssertionError("the job did not finish")
        time.sleep(0.02)
    return jobs.snapshot()
