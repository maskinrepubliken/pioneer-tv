#!/bin/bash
# Launches Chromium in kiosk mode with the Pioneer TV extension.
# Started last by session.sh, labwc's session. Edit /etc/pioneer-tv/chromium.env
# to add flags or change the profile location.
#
# Built for a Raspberry Pi 4 (4 GB): Chromium composites and rasterises on the
# VideoCore VI, and the window is 1280x720 (players cap stream quality to the
# window, and 1080p in a browser drops frames on this board). The size comes
# from /etc/pioneer-tv/board.env, written by the installer.
set -u

# Installer facts first, then site overrides, so both take effect below.
[ -f /etc/pioneer-tv/board.env ] && . /etc/pioneer-tv/board.env
[ -f /etc/pioneer-tv/chromium.env ] && . /etc/pioneer-tv/chromium.env
# The kiosk user's own override, for experiments without root.
[ -f "$HOME/.pioneer-tv/chromium.env" ] && . "$HOME/.pioneer-tv/chromium.env"
WIDTH=${PIONEER_TV_WIDTH:-1280}
HEIGHT=${PIONEER_TV_HEIGHT:-720}
# Measured at 720p: every GPU flag set plays clean; zero-copy had the lowest
# CPU. An empty PIONEER_TV_GPU_FLAGS lets Chromium decide on its own.
GPU_FLAGS=${PIONEER_TV_GPU_FLAGS-"--ignore-gpu-blocklist --enable-zero-copy"}

# Video decoding. The Pi's V4L2 decoder wedges when a stream changes
# resolution, and adaptive players change it constantly on a weak network, so
# playback pauses again and again. Measured on SVT Play at 720p with Chromium
# 152: hardware decode stalled in most samples and dropped one frame in ten;
# software H.264 stalled in none, at well under a core. Re-measured on
# Chromium 153 rpt1 (Sep 2026, which fixed the V4L2 teardown hang, see
# raspberrypi/trixie-feedback#101): the decoder no longer hangs the VideoCore,
# but in four minutes it still stalled twice, dropped 11% of frames against
# 4% for software, and saved no CPU (both peaked at 50%). Software stays; set
# PIONEER_TV_VIDEO_DECODE=hardware in chromium.env to try again on a newer
# build. The extension's codec gate (content/codecs.js) is what keeps streams
# on H.264: AV1 or VP9 in software would eat four cores.
VIDEO_DECODE=${PIONEER_TV_VIDEO_DECODE:-software}
if [ "$VIDEO_DECODE" = software ]; then
  DECODE_FLAGS="--disable-accelerated-video-decode"
else
  DECODE_FLAGS="--enable-accelerated-video-decode"
fi
PIONEER_TV_DIR=${PIONEER_TV_DIR:-/opt/pioneer-tv}
EXT_ID=dpigdefepjjejbkidlabpjlnleidgjaf
PROFILE=${PIONEER_TV_PROFILE:-$HOME/.pioneer-tv/chromium}
CACHE=${PIONEER_TV_CACHE:-/dev/shm/pioneer-tv-cache}   # RAM: the SD card must never be in the playback path
EXTRA_FLAGS=${PIONEER_TV_CHROMIUM_FLAGS:-}

LOG=${PIONEER_TV_CHROMIUM_LOG:-$HOME/.pioneer-tv/chromium.log}
mkdir -p "$PROFILE" "$CACHE" "$(dirname "$LOG")"
# The last run's output in a file of its own (the Logs sheet and tail -f read it).
exec > "$LOG" 2>&1

# Chromium leaves a 4 MB metrics file in the profile per run and a crash dump
# per crash. In a crash loop that filled the 6.8 GB card in under two hours
# (418 files, 1.7 GB of BrowserMetrics, 83 MB of dumps), after which nothing
# could start. Keep only the newest few of each.
prune() { [ -d "$1" ] && ls -1t "$1" 2>/dev/null | tail -n +$(( $2 + 1 )) | while read -r f; do rm -f "$1/$f"; done; }
prune "$PROFILE/BrowserMetrics" 3
# The extension's background worker is run from Chromium's cache of it, and
# after an update the old one went on running (Cineasterna's login and the
# tiles' way back were missing until it was reloaded by hand): the cached
# workers go at every start, and each is read from disk again.
rm -rf "$PROFILE/Default/Service Worker/ScriptCache"
prune "$HOME/.config/chromium/Crash Reports/pending" 10

# Clear "restore session" prompts left by hard power cuts.
for f in "$PROFILE/Default/Preferences"; do
  [ -f "$f" ] && sed -i 's/"exit_type":"Crashed"/"exit_type":"Normal"/; s/"exited_cleanly":false/"exited_cleanly":true/' "$f"
done

BIN=${PIONEER_TV_CHROMIUM_BIN:-$(command -v chromium-browser || command -v chromium)}
DEVTOOLS_PORT=${PIONEER_TV_DEVTOOLS_PORT:-9222}   # 127.0.0.1 only; used to open the launcher
echo "pioneer-tv: $($BIN --version 2>/dev/null), ${WIDTH}x${HEIGHT}, extension $PIONEER_TV_DIR/extension ($(grep -o '"version": "[^"]*"' "$PIONEER_TV_DIR/extension/manifest.json")), gpu: $GPU_FLAGS, decode: $VIDEO_DECODE, extra: ${EXTRA_FLAGS:-none}"

# Chromium picks its audio backend at start: wait for PipeWire's Pulse socket
# so sound goes through it (and on to HDMI) instead of raw ALSA.
for i in $(seq 1 40); do [ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native" ] && break; sleep 0.5; done
if [ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native" ]; then
  echo "pioneer-tv: sound server ready"
  # Volume is the TV's business (CEC); the Pi's own output stays at full scale.
  command -v wpctl >/dev/null && wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0 2>/dev/null
else
  echo "pioneer-tv: no sound server after 20 s, Chromium will use ALSA"
fi

# WaylandOverlayDelegation (in --disable-features below) is off: a video
# filling the window, handed to labwc as a surface of its own, came with
# round corners and the launcher's paper in the TV's four corners.
# Open the launcher through the DevTools port once Chromium is up (see open-launcher.py).
python3 "$PIONEER_TV_DIR/system/open-launcher.py" "$DEVTOOLS_PORT" "$EXT_ID" 120 &

"$BIN" \
  --remote-debugging-port="$DEVTOOLS_PORT" \
  --ozone-platform=wayland \
  --kiosk \
  --hide-scrollbars \
  --window-size="$WIDTH,$HEIGHT" \
  --window-position=0,0 \
  --user-data-dir="$PROFILE" \
  --disk-cache-dir="$CACHE" \
  --disk-cache-size=200000000 \
  --load-extension="$PIONEER_TV_DIR/extension" \
  --no-first-run \
  --noerrdialogs \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --disable-features=TranslateUI,MediaRouter,DisableLoadExtensionCommandLineSwitch,WaylandOverlayDelegation \
  --autoplay-policy=no-user-gesture-required \
  $DECODE_FLAGS \
  $GPU_FLAGS \
  --password-store=basic \
  --check-for-update-interval=31536000 \
  --lang=sv-SE \
  $EXTRA_FLAGS \
  "about:blank" &
CHROMIUM_PID=$!
# Exit when Chromium exits: the session, and with it the compositor, ends and
# systemd restarts the whole display.
wait "$CHROMIUM_PID"
