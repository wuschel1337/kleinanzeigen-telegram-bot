# Base image pinned by digest (tested version). Deliberately NOT ${BUILD_FROM}:
# the Supervisor rejects digests in build.yaml and would fall back to its own base image.
FROM ghcr.io/second-hand-friends/kleinanzeigen-bot@sha256:36965fba070a100f86231fe0139a7212a0274b8a2f96b924df144a8098490ada

USER root
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

# Python for the Telegram bot (the base image already contains Chromium,
# KasmVNC and the kleinanzeigen-bot binary at /opt/kleinanzeigen-bot)
RUN apt-get update \
 && apt-get install --no-install-recommends -y python3 python3-venv tini \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    U2NET_HOME=/opt/rembg-models \
    PYTHONUNBUFFERED=1

COPY app/requirements.txt /opt/app/requirements.txt
RUN python3 -m venv /opt/venv \
 && pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r /opt/app/requirements.txt

# Download the background removal model at build time (no download at runtime).
# Plain download + MD5 check, so the build does not import numpy/rembg
# (newer numpy wheels need an x86-64-v2 CPU, which some VMs do not expose).
RUN python - <<'PY'
import hashlib, os, urllib.request
base = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
models = {  # file name rembg looks for -> (download name, md5)
    "isnet-general-use.onnx": ("isnet-general-use.onnx", "fc16ebd8b0c10d971d3513d564d01e29"),
}
home = os.environ["U2NET_HOME"]
os.makedirs(home, exist_ok=True)
for fname, (remote, md5) in models.items():
    dst = os.path.join(home, fname)
    urllib.request.urlretrieve(base + remote, dst)
    got = hashlib.md5(open(dst, "rb").read()).hexdigest()
    assert got == md5, f"MD5 mismatch for {fname}: {got}"
PY

# Category list of kleinanzeigen-bot, used to let the AI pick a valid category
RUN python -c "import urllib.request; urllib.request.urlretrieve('https://raw.githubusercontent.com/Second-Hand-Friends/kleinanzeigen-bot/main/src/kleinanzeigen_bot/resources/categories.yaml', '/opt/app/categories.yaml')"

COPY app/ /opt/app/
COPY run.sh /run.sh
RUN chmod +x /run.sh

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/run.sh"]
