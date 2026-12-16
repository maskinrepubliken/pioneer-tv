"""Configuration: TOML file merged over built-in defaults."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_PATHS = [Path("/etc/pioneer-tv/config.toml"), Path(__file__).resolve().parent.parent / "config.toml"]

# Holding X: undo, as Ctrl+Z (the browse page takes back what X removed).
UNDO: dict[str, Any] = {"key": "KEY_Z", "modifiers": ["KEY_LEFTCTRL"]}

DEFAULTS: dict[str, Any] = {
    "daemon": {"host": "127.0.0.1", "port": 8765, "log_level": "info", "remote_hosts": []},
    "cec": {
        "enabled": True,
        "device": "/dev/cec0",
        "osd_name": "Pioneer TV",
        "tv_address": 0,
        "tv_on_gamepad_connect": True,
        "wake_on_input": True,      # a pad button while the TV is off turns it on instead
        "home_on_standby": True,    # the TV going to standby sends the box back to the launcher
        "monitor": True,
        # TV remote key (cec-ctl ui-cmd name) → action
        "remote": {
            "up": {"key": "KEY_UP"},
            "down": {"key": "KEY_DOWN"},
            "left": {"key": "KEY_LEFT"},
            "right": {"key": "KEY_RIGHT"},
            "select": {"key": "KEY_ENTER"},
            "exit": {"key": "KEY_ESC"},
            "back": {"key": "KEY_ESC"},
            "ac-back": {"key": "KEY_ESC"},
            "root-menu": {"system": "home"},
            "setup-menu": {"system": "menu"},
            "contents-menu": {"system": "menu"},
            "play": {"key": "KEY_SPACE"},
            "pause": {"key": "KEY_SPACE"},
            "stop": {"key": "KEY_SPACE"},
            "rewind": {"key": "KEY_LEFT"},
            "fast-forward": {"key": "KEY_RIGHT"},
        },
    },
    "gamepad": {
        "stick_deadzone": 0.45,      # left stick acts as a d-pad past this
        "trigger_threshold": 0.5,
        "long_press_ms": 800,
        "repeat_ms": 220,            # for actions marked repeat = true
        "unipolar_axes": ["ABS_Z", "ABS_RZ", "ABS_BRAKE", "ABS_GAS", "ABS_THROTTLE"],
        "invert_axes": [],           # e.g. ["ABS_Y", "ABS_RY"]; Nintendo pads get this automatically
        "buttons": {
            # Pads whose d-pad is buttons rather than a hat (Nintendo, some 8BitDo modes).
            "BTN_DPAD_UP": {"key": "KEY_UP"},
            "BTN_DPAD_DOWN": {"key": "KEY_DOWN"},
            "BTN_DPAD_LEFT": {"key": "KEY_LEFT"},
            "BTN_DPAD_RIGHT": {"key": "KEY_RIGHT"},
            "BTN_SOUTH": {"key": "KEY_ENTER"},
            "BTN_EAST": {"key": "KEY_ESC", "long": {"system": "back"}},      # hold: one page back
            "BTN_WEST": {"key": "KEY_SPACE", "long": UNDO},                 # hold: undo (Ctrl+Z)
            "BTN_NORTH": {"system": "keyboard"},
            # L1/R1 the TV's volume (both together: mute), buttons that cannot
            # stick; L2/R2 seek on the media panel (overlay.js), as fast as pressed.
            "BTN_TL": {"cec": "volume_down", "repeat": True},
            "BTN_TR": {"cec": "volume_up", "repeat": True},
            "BTN_TL2": {"seek": -1},
            "BTN_TR2": {"seek": 1},
            "BTN_MODE": {"system": "menu", "long": {"system": "home"}},
            "BTN_THUMBL": {"mouse_button": "BTN_RIGHT"},
            "BTN_THUMBR": {"mouse_button": "BTN_LEFT"},
        },
        "axes": {
            "ABS_HAT0X": {"negative": {"key": "KEY_LEFT"}, "positive": {"key": "KEY_RIGHT"}},
            "ABS_HAT0Y": {"negative": {"key": "KEY_UP"}, "positive": {"key": "KEY_DOWN"}},
            "ABS_X": {"negative": {"key": "KEY_LEFT"}, "positive": {"key": "KEY_RIGHT"}},
            "ABS_Y": {"negative": {"key": "KEY_UP"}, "positive": {"key": "KEY_DOWN"}},
            "ABS_RX": {"mouse": "x"},
            "ABS_RY": {"mouse": "y"},
            # L2/R2 as triggers: how hard they are pressed is how fast it seeks.
            "ABS_Z": {"seek": -1},
            "ABS_RZ": {"seek": 1},
        },
    },
    # mode "virtual": the extension draws and drives the pointer (no Wayland pointer, see README).
    # mode "uinput": a real virtual mouse device, for a compositor that can show a cursor.
    "mouse": {"mode": "virtual", "deadzone": 0.15, "max_speed": 1100.0, "curve": 2.0, "hz": 60},
    # volume_toast: our own "Volym +/−" note; off, since the TV shows its own volume.
    # home_minutes: left alone anywhere else, the box goes home after this
    # long; with no pad connected, the screensaver at once; tv_off_minutes:
    # the screensaver up that long, the TV goes off (0: never, for each).
    # screensaver: "labyrint" (the maze where covers are found) or "eld"
    # (the Mandelbrot fire and the Tao Te Ching).
    "ui": {"auto_keyboard": True, "nav_sound": True, "volume_toast": False, "home_minutes": 10, "tv_off_minutes": 5, "screensaver": "labyrint", "guest": False},
    "chromium": {"log_file": "/home/pi/.pioneer-tv/chromium.log"},
    "remote": {"token": ""},
    # RomM for the Spel pages: base URL and a client API token (see /romm/ in server.py).
    "romm": {"url": "", "api_key": ""},
    # Jellyfin for the Musik and Film & serier pages: base URL (no /web/), an API key from its
    # dashboard, and the user whose playlists they show (empty: the first
    # administrator). See /jellyfin/ in server.py.
    "jellyfin": {"url": "", "api_key": "", "user": ""},
    # Immich for the Bilder pages: base URL and an API key (Immich: Kontoinställningar
    # → API-nycklar). See /immich/ in server.py. partner_api_key: one of the
    # partner's (Immich's partner sharing), so their own pictures can be
    # changed too (server.py api_bilder).
    "immich": {"url": "", "api_key": "", "partner_api_key": ""},
    # Cineasterna's account (Knallebiblioteken's), for logging in again by
    # itself when the site has logged the box out (content/autologin.js).
    "cineasterna": {"username": "", "password": ""},
    # Google Drive, for Bilder's Ej foto (drive.py): rclone authorize's token,
    # and the folder the pictures go to.
    "drive": {"token": "", "folder": "Ej foto", "dir": "/var/lib/pioneer-tv/drive", "rclone": "rclone"},
    # Games: played in RetroArch on the TV's display (games.py). A console is
    # offered when its core is in place; pioneer-tv-cores.service installs
    # Debian's and builds the rest (system/build-cores.sh).
    "games": {
        "retroarch": "/usr/bin/retroarch",
        "user": "pi",
        "wayland_display": "",          # empty: the compositor's socket, found in runtime_dir
        "dir": "/var/lib/pioneer-tv/games",
        "cache_mb": 5120,
        "port": 55355,
        # Through PipeWire's PulseAudio side: N64 sound stuttered with
        # RetroArch's own pipewire driver and 64 ms (heard on the TV).
        "audio_driver": "pulse",
        "audio_latency": 128,
        "cores": {
            "nes": "/usr/lib/aarch64-linux-gnu/libretro/nestopia_libretro.so",
            "snes": "/usr/lib/aarch64-linux-gnu/libretro/snes9x_libretro.so",
            "genesis": "/usr/lib/aarch64-linux-gnu/libretro/genesis_plus_gx_libretro.so",
            "n64": "/var/lib/pioneer-tv/cores/mupen64plus_next_libretro.so",
            "dos": "/var/lib/pioneer-tv/cores/dosbox_pure_libretro.so",
        },
    },
    # Films and series from Jellyfin, played in mpv on the TV's display (video.py).
    "video": {
        "mpv": "/usr/bin/mpv",
        "user": "pi",
        "wayland_display": "",          # empty: the compositor's socket, found in runtime_dir
        "dir": "/var/lib/pioneer-tv/video",
    },
    # Pads by the serial number of their USB device (a 2.4 GHz dongle):
    # {"<serial>": {"name": ..., "pointer": "#rrggbb", "accent": "#rrggbb",
    # "highlight": "#rrggbb"}}: pointer fill, focus ring, and what is ochre.
    "pads": {},
    # RomM's covers and Jellyfin's pictures kept on the box's disk, made
    # small (at most max_px, WebP), all of them fetched every night at
    # prefetch_at ("" for never) (covers.py): up to cache_mb, the ones unused
    # longest let go past it; 0: none kept.
    "images": {"dir": "/var/lib/pioneer-tv/images", "cache_mb": 10240, "max_px": 600, "prefetch_at": "03:30"},
    "bluetooth": {"auto_connect": True, "reconnect_interval": 300},
    "services": [],
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load(path: str | None = None) -> dict:
    candidates = [Path(path)] if path else DEFAULT_PATHS
    for p in candidates:
        if p.is_file():
            with open(p, "rb") as f:
                data = tomllib.load(f)
            cfg = _merge(DEFAULTS, data)
            cfg["_path"] = str(p)
            return cfg
    cfg = copy.deepcopy(DEFAULTS)
    cfg["_path"] = None
    return cfg
