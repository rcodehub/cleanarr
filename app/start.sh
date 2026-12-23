#!/bin/sh
# The Dockerfile runs this as: /bin/sh /app/start.sh
# No word of the start command may contain spaces or quotes: Unraid's "Use Tailscale" option joins the command
# into one string and runs it again with eval. That option also needs the container to start as root, so the
# switch to an ordinary user happens here and not with USER in the Dockerfile.
cd /app
CONFIG_DIR="${CONFIG_DIR:-/config}"
export CONFIG_DIR
mkdir -p "$CONFIG_DIR"
run="waitress-serve --listen=0.0.0.0:${PORT:-8080} --threads=8 main:app"
if [ "$(id -u)" = 0 ]; then
  user="${PUID:-99}"; group="${PGID:-100}"
  chown "$user:$group" "$CONFIG_DIR"
  for f in settings.json state.json history.jsonl secret.key; do
    [ ! -f "$CONFIG_DIR/$f" ] || chown "$user:$group" "$CONFIG_DIR/$f"
  done
  [ ! -f "$CONFIG_DIR/db.json" ] || chmod a+r "$CONFIG_DIR/db.json"
  exec setpriv --reuid="$user" --regid="$group" --clear-groups $run
fi
exec $run
