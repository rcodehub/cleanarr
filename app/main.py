"""The web server: sign-in, request checks and the API the page uses."""
import csv
import hmac
import io
import ipaddress
import os
import re
import secrets
import threading
import time
from datetime import timedelta

from flask import Flask, Response, jsonify, redirect, request, send_from_directory, session

import config
from jobs import Busy, Jobs
from plex import Plex, explain
from store import Store, item_id

KINDS = ("duplicates", "samples")
os.makedirs(config.CONFIG_DIR, exist_ok=True)
store = Store(config.CONFIG_DIR)
plex = Plex()
jobs = Jobs(plex, store)
app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

# ---------------------------------------------------------------- sign-in
UI_USER = (os.environ.get("UI_USERNAME") or "admin").strip()
UI_PASS = os.environ.get("UI_PASSWORD", "")
AUTH_ON = bool(UI_PASS)
ALLOWED_HOSTS = {h.strip().lower() for h in re.split(r"[,; ]+", os.environ.get("ALLOWED_HOSTS") or "") if h.strip()}
OPEN_PATHS = ("/health", "/login")
FAIL_WINDOW, FAIL_MAX = 300, 8                           # 8 failures in 5 minutes lock an address out
_fails = {}
_fails_lock = threading.Lock()

print(f"[start] {config.APP_NAME} build {config.BUILD['number']}", flush=True)
print(f"[auth] sign-in required, user '{UI_USER}'" if AUTH_ON else
      "[auth] UI_PASSWORD is not set: anyone on your network can open this app and delete media", flush=True)
if config.DRY_RUN:
    print("[start] DRY_RUN is on: nothing is really deleted", flush=True)


def _secret_key():
    """Signing key for sign-ins, kept in the config folder so they survive a restart."""
    path = os.path.join(config.CONFIG_DIR, "secret.key")
    try:
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(key)
    except OSError as e:
        print(f"[auth] could not save secret.key ({e.strerror}): a restart will sign everyone out", flush=True)
    return key


app.secret_key = _secret_key()
app.config.update(SESSION_COOKIE_NAME="dupejanitor_session", SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(days=30))


def _password_mark():
    """Stored in the session, so changing the password signs everyone out."""
    return hmac.new(app.secret_key.encode(), f"{UI_USER}\0{UI_PASS}".encode(), "sha256").hexdigest()


def _locked(ip):
    now = time.time()
    with _fails_lock:
        for k in list(_fails):
            _fails[k] = [t for t in _fails[k] if now - t < FAIL_WINDOW]
            if not _fails[k]:
                del _fails[k]
        return len(_fails.get(ip, ())) >= FAIL_MAX


def _host():
    return re.sub(r":\d+$", "", request.host or "").strip("[]").lower()


def _local_name(host):
    """An address or a name that only exists on a home network. Any other name could be a website that points
    its own name at this server to get past the browser's rules (DNS rebinding)."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa", ".localhost",
                                                 ".ts.net"))


@app.before_request
def check_request():
    if request.path == "/health":
        return None
    if not AUTH_ON and not _local_name(_host()) and _host() not in ALLOWED_HOSTS:
        return Response(f"{config.APP_NAME} was opened as {_host()}, which isn't a local address. Set UI_PASSWORD, "
                        "or add this name to ALLOWED_HOSTS.", 403, mimetype="text/plain")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.path != "/login":
        # Other websites can't send this header without the permission this app never gives
        if request.headers.get("X-DupeJanitor") != "1" or request.headers.get("Sec-Fetch-Site") == "cross-site":
            return jsonify(error="This request didn't come from the app's own page."), 403
    if not AUTH_ON or request.path in OPEN_PATHS or request.path.startswith("/static/"):
        return None
    if hmac.compare_digest(session.get("mark", ""), _password_mark()):
        return None
    if request.path.startswith("/api/"):
        return jsonify(error="Sign in again.", login=True), 401
    return redirect("/login")


@app.after_request
def headers(resp):
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                            "img-src 'self' data:; connect-src 'self'; font-src 'self'; form-action 'self'; "
                            "base-uri 'none'; frame-ancestors 'self'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if not request.path.startswith("/static/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.route("/login", methods=["GET", "POST"])
def login():
    if not AUTH_ON:
        return redirect("/")
    if request.method == "GET":
        return send_from_directory(app.static_folder, "login.html")
    ip = request.remote_addr or "?"
    if _locked(ip):
        return redirect("/login?e=locked")
    user, password = request.form.get("username", ""), request.form.get("password", "")
    good = hmac.compare_digest(user.strip().lower().encode(), UI_USER.lower().encode())
    if hmac.compare_digest(password.encode(), UI_PASS.encode()) and good:
        session.clear()
        session.permanent = True
        session["mark"] = _password_mark()
        return redirect("/")
    with _fails_lock:
        _fails.setdefault(ip, []).append(time.time())
    print(f"[auth] failed sign-in from {ip}", flush=True)
    return redirect("/login?e=bad")


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


# ---------------------------------------------------------------- API
def problem(text, status=400):
    return jsonify(error=text), status


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.errorhandler(Exception)
def failed(e):
    status = getattr(e, "code", None)
    if isinstance(e, Busy):
        return problem(str(e), 409)
    if isinstance(status, int) and 400 <= status < 500:
        return problem(getattr(e, "name", "Bad request"), status)
    print(f"[error] {request.path}: {explain(e)}", flush=True)
    if config.DEBUG:
        app.logger.exception("details")
    return problem(explain(e), 500)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "icon.png")


@app.get("/health")
def health():
    return jsonify(ok=True, build=config.BUILD["number"])


@app.get("/api/status")
def status():
    return jsonify(job=jobs.snapshot(), saved=store.saved, build=config.BUILD, auth=AUTH_ON, dry_run=config.DRY_RUN)


@app.get("/api/plex")
def plex_info():
    return jsonify(plex.info(config.load(), fresh="fresh" in request.args))


@app.post("/api/scan")
def scan():
    kind = body().get("kind")
    if kind not in KINDS:
        return problem("Unknown kind of scan.")
    jobs.scan(kind)
    return jsonify(ok=True)


@app.post("/api/stop")
def stop():
    jobs.stop()
    return jsonify(ok=True)


@app.get("/api/items")
def items():
    kind = request.args.get("kind")
    if kind not in KINDS:
        return problem("Unknown list.")
    return jsonify(jobs.items(kind) or {"items": None, "at": None, "problems": []})


@app.post("/api/ignore")
def ignore():
    key, ignored = item_id(body().get("key")), body().get("ignored")
    if key is None or not isinstance(ignored, bool):
        return problem("Bad item.")
    store.set_ignored(key, ignored)
    return jsonify(ok=True)


@app.post("/api/delete")
def delete():
    kind, rows = body().get("kind"), body().get("items")
    if kind not in KINDS or not isinstance(rows, list) or not rows:
        return problem("Nothing was selected.")
    wanted = {}
    for row in rows:
        ids = row.get("ids") if isinstance(row, dict) else None
        key = row.get("key") if isinstance(row, dict) else None
        if type(key) is not int or not isinstance(ids, list) or not ids or any(type(i) is not int for i in ids):
            return problem("Bad selection.")
        # one entry per item, so the "keep one copy" check always sees everything asked for at once
        wanted[key] = list(dict.fromkeys(wanted.get(key, []) + ids))
    jobs.delete(kind, wanted)
    return jsonify(ok=True)


@app.get("/api/history")
def history():
    return jsonify(items=store.history(500))


@app.route("/api/settings", methods=["GET", "POST"])
def settings():
    if request.method == "GET":
        return jsonify(settings=config.load())
    clean, error = config.save(request.get_json(silent=True))
    return problem(error) if error else jsonify(settings=clean)


@app.get("/api/thumb/<int:key>")
def thumb(key):
    try:
        found = plex.thumb(key)
    except Exception as e:  # noqa: BLE001 - a missing poster is no reason for an error page
        if config.DEBUG:
            print(f"[thumb] {explain(e)}", flush=True)
        found = None
    if not found:
        return Response(status=404)
    return Response(found[0], mimetype=found[1], headers={"Cache-Control": "private, max-age=86400"})


def _cell(value):
    """Text a spreadsheet can't mistake for a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@app.get("/api/export.csv")
def export():
    kind = request.args.get("kind")
    found = jobs.items(kind) if kind in KINDS else None
    if not found:
        return problem("Scan first.", 404)
    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["Library", "Show", "Episode", "Title", "Year", "Suggestion", "Resolution", "HDR", "Video", "Audio",
                   "Bitrate (kbps)", "Size (bytes)", "Length (min)", "Files", "Notes"])
    for i in found["items"]:
        for v in i["versions"]:
            advice = ("ignored" if i["ignored"] else "keep" if v["id"] == i["keep"] else
                      "delete" if v["id"] in i["suggest"] else "check")
            rows.writerow(map(_cell, [
                i["library"], i.get("show"), i.get("episode"), i["title"], i["year"], advice, v["resolution"], v["hdr"],
                v["video_codec"], v["audio_codec"], v["bitrate"], v["size"],
                round(v["duration"] / 60000, 1) if v["duration"] else "", "; ".join(v["files"]),
                " ".join(n["text"] for n in i["notes"])]))
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=dupejanitor-{kind}.csv"})
