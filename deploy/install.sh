#!/usr/bin/env bash
# Replace lampOS on a dev lamp with lamp-brain-lite. Run on the lamp from ~/lamp-brain-lite:
#   sudo deploy/install.sh            install (or update) and start
#   sudo deploy/install.sh --restore  stop lite and bring the lampOS units back
# The lampOS units that were enabled are listed in /var/lib/lite-brain/lampos-enabled.txt.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=$PWD
SAVE=/var/lib/lite-brain
mkdir -p "$SAVE"

lampos_units() { systemctl list-unit-files --no-legend 'lamp*' 'lampos*' | awk '{print $1}'; }

if [ "${1:-}" = "--restore" ]; then
  systemctl disable --now lite.target 'lite-*.service' || true
  xargs -r systemctl enable < "$SAVE/lampos-enabled.txt"
  systemctl start lampos.target 2>/dev/null || xargs -r systemctl start < "$SAVE/lampos-enabled.txt"
  echo "lampOS restored"; exit 0
fi

# 1. lampOS off (once: keep the list of what was enabled)
if [ ! -s "$SAVE/lampos-enabled.txt" ]; then
  systemctl list-unit-files --no-legend --state=enabled 'lamp*' 'lampos*' | awk '{print $1}' > "$SAVE/lampos-enabled.txt"
fi
lampos_units | xargs -r systemctl disable --now 2>/dev/null || true
lampos_units | xargs -r systemctl stop 2>/dev/null || true

# 2. binaries, code, venv
install -d /opt/lite/bin /opt/lite/models/name /opt/lite/models/ears
for b in pai-body pai-controls pai-name pai-ears pai-air; do
  install -m 0755 "os/target/release/$b" /opt/lite/bin/
done
rsync -a --delete --exclude __pycache__ brain io /opt/lite/
install -m 0600 .env /opt/lite/.env
if [ ! -x /opt/lite/.venv/bin/python ]; then
  ~orangepi/.local/bin/uv venv -q /opt/lite/.venv --python 3.11
fi
~orangepi/.local/bin/uv pip install -q --python /opt/lite/.venv/bin/python websockets pillow

# 3. this lamp's own settings, models and credential (from lampOS, kept as they are)
install -d /etc/pai/body /etc/pai/controls /etc/pai/voice
[ -f /etc/pai/body/lamp.env ] || cp /etc/lampOS/body/lamp.env /etc/pai/body/
[ -f /etc/pai/controls/controls.json ] || cp /etc/lampOS/controls/controls.json /etc/lampOS/controls/controls-pins.json /etc/pai/controls/
[ -f /etc/pai/voice/credential ] || install -m 0600 /etc/lampOS/voice/credential /etc/pai/voice/credential
rsync -aL /opt/lampOS/name/models/ /opt/lite/models/name/
[ -f /opt/lampOS/ears/models/yamnet.onnx ] && cp -n /opt/lampOS/ears/models/yamnet.onnx /opt/lite/models/ears/ || true

# 3b. the slow brain: its own home, and two keys that only work on this lamp's loopback
install -d -o lampos -g lampos -m 0700 /var/lib/lite-slow /var/lib/lite-slow/.hermes /var/lib/lite-slow/work
install -o lampos -g lampos -m 0600 deploy/hermes/config.yaml /var/lib/lite-slow/.hermes/config.yaml
# Hermes writes lock files beside its packages, so it gets its own copy of them
rsync -a /var/lib/lampos-hermes/.hermes/installs/ /var/lib/lite-slow/.hermes/installs/
install -d -m 0700 /var/lib/lite-slow-io
if [ ! -s /var/lib/lite-slow-io/hermes.env ]; then
  (umask 077; printf 'API_SERVER_KEY=%s\nSLOW_LLM_KEY=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > /var/lib/lite-slow-io/hermes.env)
fi

# 3c. the reach map, if this lamp has one (without it the body keeps fixed boxes)
install -d -o lampos -g lampos /var/lib/pai-body
[ -f "deploy/reach/$(hostname).json" ] && install -o root -g root -m 0644 "deploy/reach/$(hostname).json" /var/lib/pai-body/reach-map.json || true

# 4. units
install -m 0644 deploy/units/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable lite.target lite-bus.service lite-body.service lite-controls.service lite-name.service \
  lite-ears.service lite-air.service lite-voice.service lite-light.service lite-camera.service lite-life.service lite-slow.service lite-hermes.service lite-panel.service lite-brain.service
systemctl stop 'lite-*.service' 2>/dev/null || true
rm -rf /run/pai-bus /run/pai-body
systemctl restart lite-bus.service
systemctl restart lite-panel lite-body lite-controls lite-ears lite-air lite-light lite-voice lite-name lite-camera lite-life lite-slow lite-hermes lite-brain
sleep 3
systemctl --no-pager --plain list-units 'lite-*' | head -20
