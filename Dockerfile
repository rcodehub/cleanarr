FROM python:3.15-slim

RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# Nothing installs packages at runtime, so pip goes once the app's packages are in
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3*/ensurepip /root/.cache \
 && ! python3 -m pip --version 2>/dev/null

COPY app/ /app/

ARG BUILD_NUMBER=dev
ARG BUILD_SHA=
ENV BUILD_NUMBER=$BUILD_NUMBER BUILD_SHA=$BUILD_SHA \
    CONFIG_DIR=/config PORT=8080 PUID=99 PGID=100 \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

VOLUME /config
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8080'), timeout=4)" || exit 1

# See start.sh for why this is a script and why it starts as root
CMD ["/bin/sh", "/app/start.sh"]
