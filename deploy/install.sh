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

# lampOS's parts were called lamp-*, now pai-* (the old names are aliases of them). Its web server holds port 80, which the panel needs.
# Not the speaker's level (no part of lampOS as such), and nothing of the Wi-Fi, which is the system's own.
OWNER=$(id -un lampos 2>/dev/null || id -un pai)
lampos_units() {  # $1: only those in this state
  systemctl list-unit-files --no-legend ${1:+--state=$1} 'lamp*' 'lampos*' 'pai*' nginx.service |
    awk '$2 != "alias" && $1 !~ /^lamp-(cmedia-speaker|journal-setup)/ {print $1}'
}
lampos_stop() { systemctl stop 'pai*' 'lamp-[!cj]*' 'lampos*' nginx.service 2>/dev/null || true; }

if [ "${1:-}" = "--restore" ]; then
  systemctl disable --now lite.target 'lite-*.service' || true
  [ ! -f "$SAVE/reach-map.lampos.json" ] || install -m 0644 "$SAVE/reach-map.lampos.json" /var/lib/pai-body/reach-map.json
  xargs -r systemctl enable < "$SAVE/lampos-enabled.txt"
  rm -rf /run/pai-bus /run/pai-body; [ ! -d /run/lampos-bus ] || ln -s lampos-bus /run/pai-bus  # as it was
  systemctl start nginx 2>/dev/null || true
  systemctl start pai.target 2>/dev/null || systemctl start lampos.target 2>/dev/null || xargs -r systemctl start < "$SAVE/lampos-enabled.txt"
  echo "lampOS restored"; exit 0
fi

# 1. lampOS off (once: keep the list of what was enabled)
if [ ! -s "$SAVE/lampos-enabled.txt" ]; then
  lampos_units enabled > "$SAVE/lampos-enabled.txt"
fi
xargs -r systemctl disable --now < "$SAVE/lampos-enabled.txt" 2>/dev/null || true
lampos_stop

# 2. binaries, code, venv
install -d /opt/lite/bin /opt/lite/models/name /opt/lite/models/ears
for b in pai-body pai-controls pai-name pai-ears pai-air; do
  install -m 0755 "os/target/release/$b" /opt/lite/bin/
done
rsync -a --delete --exclude __pycache__ brain io /opt/lite/
install -m 0600 .env /opt/lite/.env
if [ ! -x /opt/lite/.venv/bin/python ]; then
  python3.11 -m venv /opt/lite/.venv
fi
/opt/lite/.venv/bin/python -c "import websockets, PIL" 2>/dev/null || /opt/lite/.venv/bin/python -m pip install -q websockets pillow

[ ! -d demo ] || rsync -a --exclude __pycache__ --exclude track.wav --exclude track2.wav --exclude reel.wav demo /opt/lite/

# 3. this lamp's own settings, models and credential (from lampOS, kept as they are)
install -d /etc/pai/body /etc/pai/controls /etc/pai/voice
[ -f /etc/pai/body/lamp.env ] || cp /etc/lampOS/body/lamp.env /etc/pai/body/
[ -f /etc/pai/controls/controls.json ] || cp /etc/lampOS/controls/controls.json /etc/lampOS/controls/controls-pins.json /etc/pai/controls/
[ -f /etc/pai/voice/credential ] || install -m 0600 /etc/lampOS/voice/credential /etc/pai/voice/credential
for OS in /opt/pai /opt/lampOS; do [ ! -d $OS/name/models ] || break; done
rsync -aL $OS/name/models/ /opt/lite/models/name/
[ -f $OS/ears/models/yamnet.onnx ] && cp -n $OS/ears/models/yamnet.onnx /opt/lite/models/ears/ || true

# 3b. the slow brain: its own home, and two keys that only work on this lamp's loopback
install -d -o $OWNER -g $OWNER -m 0700 /var/lib/lite-slow /var/lib/lite-slow/.hermes /var/lib/lite-slow/work
install -o $OWNER -g $OWNER -m 0600 deploy/hermes/config.yaml /var/lib/lite-slow/.hermes/config.yaml
# Hermes writes lock files beside its packages, so it gets its own copy of them
rsync -a /var/lib/$OWNER-hermes/.hermes/installs/ /var/lib/lite-slow/.hermes/installs/
install -d -m 0700 /var/lib/lite-slow-io
if [ ! -s /var/lib/lite-slow-io/hermes.env ]; then
  (umask 077; printf 'API_SERVER_KEY=%s\nSLOW_LLM_KEY=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > /var/lib/lite-slow-io/hermes.env)
fi

# 3c. the reach map, if this lamp has one (without it the body keeps fixed boxes)
install -d -o $OWNER -g $OWNER /var/lib/pai-body
[ ! -f /var/lib/pai-body/reach-map.json ] || cp -n /var/lib/pai-body/reach-map.json "$SAVE/reach-map.lampos.json"
[ -f "deploy/reach/$(hostname).json" ] && install -o root -g root -m 0644 "deploy/reach/$(hostname).json" /var/lib/pai-body/reach-map.json || true

# 4. units
install -m 0644 deploy/units/* /etc/systemd/system/
[ "$OWNER" = lampos ] || sed -i "s/lampos/$OWNER/g" /etc/systemd/system/lite-*.service
systemctl daemon-reload
systemctl enable lite.target lite-bus.service lite-body.service lite-controls.service lite-name.service \
  lite-ears.service lite-air.service lite-voice.service lite-light.service lite-camera.service lite-life.service lite-lamps.service lite-slow.service lite-hermes.service lite-panel.service lite-brain.service
systemctl stop 'lite-*.service' 2>/dev/null || true
rm -rf /run/pai-bus /run/pai-body
systemctl restart lite-bus.service
systemctl restart lite-panel lite-body lite-controls lite-ears lite-air lite-light lite-voice lite-name lite-camera lite-life lite-lamps lite-slow lite-hermes lite-brain
sleep 3
systemctl --no-pager --plain list-units 'lite-*' | head -20
