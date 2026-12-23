"""Starts a built image and checks it: python3 tests/check_image.py <image>  (needs Docker; not part of test_*.py)"""
import json
import subprocess
import sys
import time

IMAGE = sys.argv[1]


def docker(*args, ok=True):
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    if ok and r.returncode:
        sys.exit(f"docker {' '.join(args)}\n{r.stdout}{r.stderr}")
    return r.stdout + r.stderr


def check(name, *options, command=()):
    box = docker("run", "-d", "--security-opt=no-new-privileges:true", *options, IMAGE, *command).strip()
    get = ("exec", box, "python3", "-c", "import urllib.request as u;print(u.urlopen('http://127.0.0.1:8080/health').read().decode())")
    try:
        for _ in range(40):
            out = docker(*get, ok=False)
            if '"ok":true' in out:
                break
            time.sleep(0.5)
        else:
            sys.exit(f"{name}: did not start\n{docker('logs', box, ok=False)}")
        user = docker("exec", box, "sh", "-c", "for p in /proc/[0-9]*; do grep -q waitress $p/cmdline && grep ^Uid $p/status; done").split()
        files = docker("exec", box, "stat", "-c", "%u:%g %n", "/config/secret.key").split()[0]
        print(f"{name}: running as {user[1]}, files owned by {files}")
        return user[1], files
    finally:
        docker("rm", "-f", "-v", box)


assert check("default") == ("99", "99:100")
assert check("PUID/PGID", "-e", "PUID=1000", "-e", "PGID=1001") == ("1000", "1000:1001")
assert check("--user", "--user", "1234:1234", "--tmpfs", "/config:mode=777") == ("1234", "1234:1234")
# Unraid's "Use Tailscale" option joins the command into one string and runs it again with eval
cmd = " ".join(json.loads(docker("inspect", "-f", "{{json .Config.Cmd}}", IMAGE)))
assert check("Tailscale hook", command=("sh", "-c", f'eval "exec {cmd}"')) == ("99", "99:100")
print("IMAGE OK")
