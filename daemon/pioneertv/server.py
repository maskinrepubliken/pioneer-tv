"""HTTP + WebSocket server (aiohttp).

  /ws            bridge to the Chromium extension
  /              settings page (also reachable over Tailscale via `tailscale serve`)
  /api/...       JSON API used by the settings page
  /romm/...      RomM's API and assets with the API key added, for the Spel pages
  /jellyfin/...  Jellyfin's library and audio with the API key added, for the Musik pages
  /immich/...    Immich's albums, timeline, people and pictures with the API key added, for the Bilder pages
  /immich-partner/...  the same with the partner's key: their own albums and people
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import urlparse

import aiohttp
from aiohttp import WSMsgType, web

from . import drive, imagecache, immich, jellyfin, romm, schedule, settings, sysinfo, updater, wifitest
from .covers import Covers, Passed
from .overlay import Router

log = logging.getLogger("pioneertv.server")
WEB_DIR = Path(__file__).resolve().parent / "web"
EXT_DIR = Path(__file__).resolve().parent.parent.parent / "extension"  # repo and /opt layouts both
LOCAL_PEERS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
# Sites the box logs in to again by itself (api_login), by their config key.
LOGIN_SITES = {"cineasterna"}


# The Bilder pages' changes beyond a picture's own (Server._bilder_admin).
BILDER_ADMIN = frozenset({"album_new", "album_name", "album_cover", "album_add", "album_remove", "album_delete",
                          "person_name", "person_hide", "trash_empty", "trash_restore"})


def immich_refusal(code: int) -> str:
    """What Immich's refusal says, in Swedish."""
    return ("Immich svarar inte" if code == 0 else "Nyckeln får inte ändra i Immich" if code in (401, 403)
            else "Bara dina egna bilder går att ändra" if code == 400 else f"Immich svarade {code}")


class Server:
    def __init__(self, cfg: dict, on_command: Callable[[dict], Coroutine], hooks: dict[str, Any]) -> None:
        self.cfg = cfg
        self.host = cfg["daemon"]["host"]
        self.port = cfg["daemon"]["port"]
        self.on_command = on_command
        self.hooks = hooks  # status(), system_action(name), cec(name), config_changed()
        self.clients: set[web.WebSocketResponse] = set()
        self.current_url: str | None = None
        self.router = Router()           # the overlay's panels or the page's (overlay.py)
        self._tasks: set[asyncio.Task] = set()
        self.proxy_session: aiohttp.ClientSession | None = None
        self._jellyfin_user: tuple[tuple, dict] | None = None   # (url, key, wanted) -> user
        self.covers = Covers(cfg)        # pictures kept on the disk, and fetched at night
        self.app = web.Application(middlewares=[self.auth_middleware])
        self.app.router.add_get("/ws", self.ws_handler)
        self.app.router.add_get("/", self.index)
        self.app.router.add_get("/fjarr", self.remote_page)
        self.app.router.add_static("/static", WEB_DIR, show_index=False)
        if EXT_DIR.is_dir():
            self.app.router.add_static("/ext", EXT_DIR, show_index=False)
        self.app.on_response_prepare.append(self._page_headers)
        api = [
            ("GET", "/api/status", self.api_status),
            ("GET", "/api/settings", self.api_settings_get),
            ("PUT", "/api/settings", self.api_settings_put),
            ("GET", "/api/wifi/networks", self.api_wifi_networks),
            ("POST", "/api/wifi/connect", self.api_wifi_connect),
            ("GET", "/api/wifi/saved", self.api_wifi_saved),
            ("POST", "/api/wifi/auto", self.api_wifi_auto),
            ("POST", "/api/wifi/forget", self.api_wifi_forget),
            ("POST", "/api/wifi/add", self.api_wifi_add),
            ("POST", "/api/wifi/compare", self.api_wifi_compare),
            ("GET", "/api/bluetooth/devices", self.api_bt_devices),
            ("POST", "/api/bluetooth/scan", self.api_bt_scan),
            ("POST", "/api/bluetooth/pair", self.api_bt_pair),
            ("POST", "/api/bluetooth/{action}", self.api_bt_action),
            ("POST", "/api/cec", self.api_cec),
            ("POST", "/api/toast", self.api_toast),
            ("POST", "/api/home", self.api_home),
            ("GET", "/api/login/{site}", self.api_login),
            ("POST", "/api/remote", self.api_remote),
            ("GET", "/api/cec/trace", self.api_cec_trace),
            ("GET", "/api/input/events", self.api_input_events),
            ("GET", "/api/cec/topology", self.api_cec_topology),
            ("POST", "/api/cec/raw", self.api_cec_raw),
            ("POST", "/api/system", self.api_system),
            ("GET", "/api/logs", self.api_logs),
            ("GET", "/api/update", self.api_update_check),
            ("POST", "/api/update", self.api_update_start),
            ("GET", "/api/update/status", self.api_update_status),
            ("GET", "/api/games", self.api_games_status),
            ("POST", "/api/games/{action}", self.api_games_action),
            ("POST", "/api/bilder/{action}", self.api_bilder),
            ("GET", "/api/games/points/{point}.png", self.api_games_point_picture),
            ("GET", "/api/video", self.api_video_status),
            ("GET", "/api/audio", self.api_audio_status),
            ("GET", "/api/channels", self.api_channels),
            ("POST", "/api/audio/{action}", self.api_audio_action),
            ("POST", "/api/video/{action}", self.api_video_action),
            ("GET", "/api/jellyfin", self.api_jellyfin),
            ("GET", "/api/services", self.api_services),
            ("GET", "/api/images", self.api_images),
            ("GET", "/api/finds", self.api_finds),
            ("POST", "/api/saver/preview", self.api_saver_preview),
            ("POST", "/api/images/clear", self.api_images_clear),
        ]
        for method, path, handler in api:
            self.app.router.add_route(method, path, handler)
        self.app.router.add_route("*", "/romm/{path:.*}", self.romm_proxy)
        self.app.router.add_route("*", "/jellyfin/{path:.*}", self.jellyfin_proxy)
        self.app.router.add_route("*", "/immich/{path:.*}", self.immich_proxy)
        self.app.router.add_route("*", "/immich-partner/{path:.*}", self.immich_partner_proxy)
        self.app.on_cleanup.append(self._close_proxy_session)

    # ------------------------------------------------------------ pages
    async def _page_headers(self, request: web.Request, response: web.StreamResponse) -> None:
        # The pages and scripts under /ext/ change with every update, and with
        # no caching headers Chromium kept serving an old spela.js from its
        # cache after one (seen on the box). Asking it to revalidate costs a
        # local round trip that the ETag usually answers with a 304.
        if request.path.startswith(("/ext/", "/static/")):
            response.headers["Cache-Control"] = "no-cache"

    # ------------------------------------------------------------ auth
    @web.middleware
    async def auth_middleware(self, request: web.Request, handler):
        # The kiosk shows third-party sites on the same machine as this API.
        # A page could POST here cross-origin, so state changes must come
        # from our own pages, the extension, or a non-browser client.
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin and not origin.startswith("chrome-extension://"):
                # Behind `tailscale serve` the scheme differs and the host may be forwarded.
                # "null" (a sandboxed frame, a file) is never one of ours.
                own_hosts = {request.host}
                if request.headers.get("X-Forwarded-Host"):
                    own_hosts.add(request.headers["X-Forwarded-Host"])
                if origin == "null" or urlparse(origin).netloc not in own_hosts:
                    return web.json_response({"error": "cross-origin request refused"}, status=403)
        token = (self.cfg.get("remote") or {}).get("token") or ""
        peer = request.remote or ""
        if token and peer not in LOCAL_PEERS:
            supplied = (
                request.query.get("token")
                or request.cookies.get("pioneertv_token")
                or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            )
            if supplied != token:
                return web.json_response({"error": "unauthorized"}, status=401)
            resp = await handler(request)
            if request.query.get("token"):
                resp.set_cookie("pioneertv_token", token, httponly=True, samesite="Strict", max_age=90 * 86400)
            return resp
        return await handler(request)

    # ------------------------------------------------------------ pages
    async def index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "settings.html")

    async def api_login(self, request: web.Request) -> web.Response:
        """A site's account, for the extension to log in again by itself
        (content/autologin.js, through background.js): to the box alone."""
        if (request.remote or "") not in LOCAL_PEERS:
            return web.json_response({"error": "local only"}, status=403)
        site = request.match_info["site"]
        acct = self.cfg.get(site) if site in LOGIN_SITES else None
        if not acct or not acct.get("username") or not acct.get("password"):
            return web.json_response({"error": "unset"}, status=404)
        return web.json_response({"username": acct["username"], "password": acct["password"]})

    async def remote_page(self, request: web.Request) -> web.StreamResponse:
        """Fjärrkontrollen: a pad's buttons on a phone (web/remote.html)."""
        return web.FileResponse(WEB_DIR / "remote.html")

    async def api_remote(self, request: web.Request) -> web.Response:
        """A button of the phone's remote, {button, down}: as the pad's
        (main.py's REMOTE)."""
        data = await self._json(request)
        press = self.hooks.get("remote")
        if not callable(press):
            return web.json_response({"ok": False}, status=503)
        ok = await press(str(data.get("button", "")), bool(data.get("down")))
        return web.json_response({"ok": ok}, status=200 if ok else 400)

    # ------------------------------------------------------------ websocket
    def guest(self) -> bool:
        """Gästläge (ui.guest): the box lent out; Bilder is neither listed
        nor served, and the screensaver is Eld (saver.js)."""
        return bool(self.cfg.get("ui", {}).get("guest"))

    def shown_services(self) -> list:
        """The services the pages list: all, but Bilder in gästläge."""
        services = self.cfg["services"]
        if self.guest():
            services = [s for s in services if "library=bilder" not in s.get("url", "")]
        return services

    def config_message(self) -> dict:
        return {
            "type": "config",
            "services": self.shown_services(),
            "ui": self.cfg.get("ui", {}),
            "settings_url": f"http://127.0.0.1:{self.port}/",
            "overlay": self.router.present,
        }

    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self.clients.add(ws)
        log.info("extension connected (%d clients)", len(self.clients))
        try:
            await ws.send_json(self.config_message())
            status = self.hooks.get("last_status")
            if callable(status) and (s := status()):
                await ws.send_json(s)
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                t = data.get("type")
                if t == "ping":
                    await ws.send_json({"type": "pong"})
                elif t == "navigate":
                    self.current_url = data.get("url")
                    log.info("page: %s", self.current_url)
                elif t == "hello":
                    log.info("hello from %s %s", data.get("client"), data.get("version"))
                    if data.get("client") == "overlay":
                        self.router.connected(ws)
                        await self.broadcast(self.config_message())
                        # The screensaver up before the overlay was there (the
                        # daemon and the overlay starting together): it is told now.
                        idle = self.hooks.get("idle")
                        if idle and idle.showing:
                            await self.broadcast({"type": "event", "name": "saver", "show": True})
                            if idle.resting:
                                await self.broadcast({"type": "event", "name": "rest", "on": True})
                elif t in ("overlay_menu", "relay", "toast", "webvideo", "page_menu"):
                    # A site's video playing: the music (audio.py) gives way.
                    if t == "webvideo" and data.get("present") and data.get("paused") is False:
                        await self.quiet("en video på en sida")
                    for event in self.router.handle(data):
                        await self.broadcast(event)
                        # mpv is no page: the quick menu pauses it here.
                        if event.get("name") == "media" and self.hooks.get("video"):
                            await self.hooks["video"].media(event["action"])
                elif t == "loaded":
                    self.current_url = data.get("url")
                    self.router.loaded()
                    # The music plays only while its page's Spelas nu is open: a page loading is one left.
                    await self.quiet("en annan sida")
                    await self.broadcast({"type": "event", "name": "loaded", "url": self.current_url, "target": "overlay"})
                elif t == "activity" and self.hooks.get("idle"):
                    self.hooks["idle"].page(data)
                    if data.get("playing"):
                        await self.quiet("en sida spelar")
                elif t == "debug":
                    log.info("extension: %s", str(data.get("text", ""))[:500])
                else:
                    await self.on_command(data)
        finally:
            self.clients.discard(ws)
            log.info("extension disconnected (%d clients)", len(self.clients))
            if self.router.disconnected(ws):
                # Not awaited here: a socket that closed may have its handler
                # cancelled, and a send cut off by that leaves half a frame on
                # every other socket, which then breaks (seen in the tests).
                task = asyncio.create_task(self.broadcast(self.config_message()))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        return ws

    async def broadcast(self, msg: dict) -> None:
        if not self.clients:
            return
        data = json.dumps(self.router.tag(msg))
        await asyncio.gather(*(c.send_str(data) for c in list(self.clients)), return_exceptions=True)

    # ------------------------------------------------------------ RomM, Jellyfin
    async def romm_proxy(self, request: web.Request) -> web.StreamResponse:
        # Only the Spel pages, which the daemon serves itself, may use RomM's
        # key: any read or write another site's page sends is refused.
        if request.method not in romm.METHODS:
            return web.json_response({"error": "method_not_allowed"}, status=405)
        if request.headers.get("Sec-Fetch-Site", "") not in romm.OWN_FETCH_SITES:
            return web.json_response({"error": "cross-site request refused"}, status=403)
        cfg = self.cfg.get("romm") or {}
        target = romm.target_url(cfg.get("url", ""), request.match_info["path"], request.query_string)
        if target is None:
            return web.json_response({"error": "not_found"}, status=404)
        if not cfg.get("api_key"):
            return web.json_response({"error": "no_key"}, status=503)
        headers = romm.request_headers(request.headers, cfg["api_key"])
        if self.covers.cache and imagecache.wanted("romm", request.method, request.match_info["path"], request.headers):
            if picture := await self.covers.picture("romm", cfg["url"], request.match_info["path"],
                                                    request.query_string, headers):
                return self._picture(picture)
        return await self._forward(request, target, headers, romm.RESPONSE_HEADERS, "romm")

    async def jellyfin_proxy(self, request: web.Request) -> web.StreamResponse:
        # As RomM's: only the box's own pages (the Musik pages) get the key.
        if request.method not in jellyfin.METHODS:
            return web.json_response({"error": "method_not_allowed"}, status=405)
        if request.headers.get("Sec-Fetch-Site", "") not in romm.OWN_FETCH_SITES:
            return web.json_response({"error": "cross-site request refused"}, status=403)
        cfg = self.cfg.get("jellyfin") or {}
        target = jellyfin.target_url(cfg.get("url", ""), request.match_info["path"], request.query_string,
                                     request.method)
        if target is None:
            return web.json_response({"error": "not_found"}, status=404)
        if not cfg.get("api_key"):
            return web.json_response({"error": "no_key"}, status=503)
        headers = jellyfin.request_headers(request.headers, cfg["api_key"])
        if self.covers.cache and imagecache.wanted("jellyfin", request.method, request.match_info["path"], request.headers):
            if picture := await self.covers.picture("jellyfin", cfg["url"], request.match_info["path"],
                                                    request.query_string, headers):
                return self._picture(picture)
        return await self._forward(request, target, headers, jellyfin.RESPONSE_HEADERS, "jellyfin")

    async def immich_partner_proxy(self, request: web.Request) -> web.StreamResponse:
        """The same reading, with the partner's key: their own albums and
        people, which one's own key does not see (partner sharing shares
        the timeline alone)."""
        return await self.immich_proxy(request, "partner_api_key")

    async def immich_proxy(self, request: web.Request, which: str = "api_key") -> web.StreamResponse:
        # As RomM's: only the box's own pages (the Bilder pages) get the key.
        if self.guest():
            return web.json_response({"error": "guest"}, status=403)
        if request.method not in immich.METHODS:
            return web.json_response({"error": "method_not_allowed"}, status=405)
        if request.headers.get("Sec-Fetch-Site", "") not in romm.OWN_FETCH_SITES:
            return web.json_response({"error": "cross-site request refused"}, status=403)
        cfg = self.cfg.get("immich") or {}
        target = immich.target_url(cfg.get("url", ""), request.match_info["path"], request.query_string, request.method)
        if target is None:
            return web.json_response({"error": "not_found"}, status=404)
        if not cfg.get(which):
            return web.json_response({"error": "no_key"}, status=503)
        return await self._forward(request, target, immich.request_headers(request.headers, cfg[which]),
                                   immich.RESPONSE_HEADERS, "immich")

    async def api_bilder(self, request: web.Request) -> web.Response:
        """The Bilder pages' changes in Immich, the only writes they have
        (/immich/ itself only reads). A picture's (the viewer's A panel):
        favorite {id, on}, archive {id, on}, trash {id} (to Immich's trash,
        which keeps it a while; forever: gone for good), restore {id} (out
        of it), not_photo {id}
        (the original kept in the Google Drive's folder first, drive.py,
        then to the trash: in the background, one at a time, an event
        "bilder" {id, action: moved | failed | cancelled} and a toast when
        it is done; cancel {id} calls one off). The albums, the people and
        the trash: see _bilder_admin. Each with its owner's key: one's own,
        or the partner's for theirs."""
        if self.guest():
            return web.json_response({"ok": False, "error": "guest"}, status=403)
        cfg = self.cfg.get("immich") or {}
        url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key", "")
        if not url or not key:
            return web.json_response({"ok": False, "message": "no_key"}, status=503)
        data = await self._json(request)
        headers = {"x-api-key": key, "Accept": "application/json", "Accept-Encoding": "identity"}

        async def call(method: str, path: str, body=None, headers=headers) -> tuple[int, object]:
            try:
                async with self._session().request(method, f"{url}/{path}", json=body, headers=headers,
                                                   timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    raw = await resp.read()
                    try:
                        return resp.status, json.loads(raw) if raw else None
                    except ValueError:
                        return resp.status, None
            except (aiohttp.ClientError, asyncio.TimeoutError):
                return 0, None

        action = request.match_info["action"]
        if action in BILDER_ADMIN:
            return await self._bilder_admin(action, data, url, cfg, call)
        asset = str(data.get("id") or "")
        if not re.fullmatch(immich.ID, asset):
            return web.json_response({"ok": False, "message": "okänd bild"}, status=400)
        if not hasattr(self, "_moves"):
            self._moves: dict[str, asyncio.Task] = {}
        if action == "cancel":
            task = self._moves.get(asset)
            if task and not task.done():
                task.cancel()
            return web.json_response({"ok": True})
        if action not in ("favorite", "archive", "trash", "restore", "not_photo"):
            return web.json_response({"ok": False, "message": "okänd åtgärd"}, status=404)
        # Immich lets only a picture's owner change it: the partner's own
        # pictures with the partner's key (both are the box's users alike).
        code, info = await call("GET", f"api/assets/{asset}")
        owner = (info or {}).get("ownerId") if code == 200 else None
        if owner and owner != await self._immich_user(url, key):
            partner = cfg.get("partner_api_key", "")
            if not partner or await self._immich_user(url, partner) != owner:
                name = ((info or {}).get("owner") or {}).get("name") or "partnern"
                return web.json_response({"ok": False, "message": f"Lägg in {name}s API-nyckel under Inställningar → Tjänster → Immich"},
                                         status=409)
            headers = {**headers, "x-api-key": partner}
        if action == "favorite":
            code, _ = await call("PUT", f"api/assets/{asset}", {"isFavorite": bool(data.get("on"))}, headers)
        elif action == "archive":
            code, _ = await call("PUT", f"api/assets/{asset}", {"visibility": "archive" if data.get("on") else "timeline"}, headers)
        elif action == "trash":
            code, _ = await call("DELETE", "api/assets", {"ids": [asset], "force": bool(data.get("forever"))}, headers)
        elif action == "restore":
            code, _ = await call("POST", "api/trash/restore/assets", {"ids": [asset]}, headers)
        else:
            if not self.cfg.get("drive", {}).get("token"):
                return web.json_response({"ok": False, "message": "Google Drive är inte kopplat (Inställningar → Tjänster)"}, status=409)
            if asset not in self._moves:
                self._moves[asset] = asyncio.create_task(self._move(url, headers, asset))
            return web.json_response({"ok": True, "queued": True})
        if code in (200, 201, 204):
            return web.json_response({"ok": True})
        log.warning("immich %s %s: %s", action, asset, code)
        return web.json_response({"ok": False, "message": immich_refusal(code)}, status=409)

    async def _bilder_admin(self, action: str, data: dict, url: str, cfg: dict, call) -> web.Response:
        """The albums, the people and the trash, from the Bilder pages:
        album_new {name, ids?, way} (an album, with pictures or none; way
        "partner" makes it the partner's), album_name {album, name},
        album_cover {album, id}, album_add and album_remove {album, ids},
        album_delete {album} (the album only: its pictures stay);
        person_name {person, name}, person_hide {person, on};
        trash_empty and trash_restore {way} (all of one's trash, gone for
        good or back). An album or a person with its owner's key."""
        key, partner = cfg.get("api_key", ""), cfg.get("partner_api_key", "")
        refuse = lambda message, status=400: web.json_response({"ok": False, "message": message}, status=status)   # noqa: E731
        keyed = lambda k: {"x-api-key": k, "Accept": "application/json", "Accept-Encoding": "identity"}           # noqa: E731
        ids = [i for i in (data.get("ids") or []) if isinstance(i, str) and re.fullmatch(immich.ID, i)][:1000]
        name = str(data.get("name") or "").strip()[:200]
        if data.get("way") == "partner" and not partner:
            return refuse("Lägg in partnerns API-nyckel under Inställningar → Tjänster → Immich", 409)
        way = keyed(partner if data.get("way") == "partner" else key)

        if action.startswith("album_") and action != "album_new":
            album = str(data.get("album") or "")
            if not re.fullmatch(immich.ID, album):
                return refuse("okänt album")
            k = await self._album_key(url, album, key, partner, call)
            if not k:
                return refuse("Albumet går inte att ändra härifrån (någon annans, eller borta)", 409)
            headers, path = keyed(k), f"api/albums/{album}"
            if action == "album_name":
                if not name:
                    return refuse("Albumet behöver ett namn")
                request = ("PATCH", path, {"albumName": name})
            elif action == "album_cover":
                cover = str(data.get("id") or "")
                if not re.fullmatch(immich.ID, cover):
                    return refuse("okänd bild")
                request = ("PATCH", path, {"albumThumbnailAssetId": cover})
            elif action == "album_delete":
                request = ("DELETE", path, None)
            else:
                if not ids:
                    return refuse("inga bilder")
                request = ("PUT" if action == "album_add" else "DELETE", f"{path}/assets", {"ids": ids})
        elif action == "album_new":
            if not name:
                return refuse("Albumet behöver ett namn")
            headers, request = way, ("POST", "api/albums", {"albumName": name, "assetIds": ids})
        elif action in ("person_name", "person_hide"):
            person = str(data.get("person") or "")
            if not re.fullmatch(immich.ID, person):
                return refuse("okänd person")
            k = None
            for candidate in (key, partner):
                if candidate and (await call("GET", f"api/people/{person}", None, keyed(candidate)))[0] == 200:
                    k = candidate
                    break
            if not k:
                return refuse("Personen går inte att ändra härifrån", 409)
            body = {"name": name} if action == "person_name" else {"isHidden": bool(data.get("on"))}
            headers, request = keyed(k), ("PUT", f"api/people/{person}", body)
        else:
            headers, request = way, ("POST", "api/trash/empty" if action == "trash_empty" else "api/trash/restore", None)

        code, body = await call(*request, headers)
        if code not in (200, 201, 204):
            log.warning("immich %s: %s", action, code)
            return refuse(immich_refusal(code), 409)
        out: dict = {"ok": True}
        if action == "album_new" and isinstance(body, dict):
            out["id"] = body.get("id")
        if action in ("album_add", "album_remove") and isinstance(body, list):
            done = sum(1 for r in body if isinstance(r, dict) and r.get("success"))
            out["done"] = done
            if not done:
                errors = {r.get("error") for r in body if isinstance(r, dict)}
                message = ("Redan i albumet" if action == "album_add" and errors == {"duplicate"}
                           else "Inte i albumet" if errors == {"not_found"} else "Det gick inte")
                return refuse(message, 409)
        return web.json_response(out)

    async def _album_key(self, url: str, album: str, key: str, partner: str, call) -> str | None:
        """The key of an album's owner: one's own, or the partner's (an album
        only shared with one is its owner's to change)."""
        for candidate in (key, partner):
            if not candidate:
                continue
            code, info = await call("GET", f"api/albums/{album}?withoutAssets=true", None,
                                    {"x-api-key": candidate, "Accept": "application/json", "Accept-Encoding": "identity"})
            if code != 200 or not isinstance(info, dict):
                continue
            owner = next((u.get("user", {}).get("id") for u in info.get("albumUsers") or [] if u.get("role") == "owner"),
                         info.get("ownerId"))
            if owner and owner == await self._immich_user(url, candidate):
                return candidate
        return None

    async def _move(self, url: str, headers: dict, asset: str) -> None:
        """Ej foto in the background: into the Drive, then to Immich's trash;
        one at a time (the box's upload is the slow part), said when done."""
        if not hasattr(self, "_move_lock"):
            self._move_lock = asyncio.Lock()
        action, message = "failed", ""
        try:
            async with self._move_lock:
                ok, message = await self._to_drive(url, headers, asset)
                if ok:
                    async with self._session().delete(f"{url}/api/assets", json={"ids": [asset], "force": False}, headers=headers,
                                                      timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        ok = resp.status in (200, 204)
                    message = "" if ok else "I Google Drive, men Immich tog inte bort den"
                action = "moved" if ok else "failed"
        except asyncio.CancelledError:
            action = "cancelled"
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.warning("immich trash %s: %s", asset, exc)
            message = "I Google Drive, men Immich svarade inte"
        finally:
            self._moves.pop(asset, None)
        if action == "failed":
            log.warning("ej foto %s: %s", asset, message)
        await self.broadcast({"type": "event", "name": "bilder", "id": asset, "action": action, "message": message})
        text = {"moved": "Flyttad till Google Drive", "cancelled": "Flytten avbröts"}.get(action) or f"Kunde inte flytta: {message}"
        for event in self.router.handle({"type": "toast", "text": text, "icon": "folder" if action == "moved" else "info"}):
            await self.broadcast(event)

    async def _immich_user(self, url: str, key: str) -> str | None:
        """Whose an Immich key is (its user's id), asked once a key."""
        if not hasattr(self, "_immich_users"):
            self._immich_users: dict[tuple, str] = {}
        if (url, key) not in self._immich_users:
            try:
                async with self._session().get(f"{url}/api/users/me", headers={"x-api-key": key, "Accept-Encoding": "identity"},
                                               timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200:
                        return None
                    self._immich_users[(url, key)] = json.loads(await resp.read()).get("id")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                return None
        return self._immich_users[(url, key)]

    async def _to_drive(self, url: str, headers: dict, asset: str) -> tuple[bool, str]:
        """An asset's original, from Immich into the Google Drive's folder."""
        if not hasattr(self, "_drive"):
            self._drive = drive.Drive(self.cfg)
        if not self._drive.ready():
            return False, "Google Drive är inte kopplat (Inställningar → Tjänster)"
        tmp = self._drive.root / "tmp"
        path = tmp / asset
        try:
            return await self._fetch_and_put(url, headers, asset, tmp, path)
        finally:
            path.unlink(missing_ok=True)             # done, failed or called off: nothing left behind

    async def _fetch_and_put(self, url: str, headers: dict, asset: str, tmp: Path, path: Path) -> tuple[bool, str]:
        try:
            async with self._session().get(f"{url}/api/assets/{asset}", headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=15)) as resp:
                info = json.loads(await resp.read()) if resp.status == 200 else {}
            name = str(info.get("originalFileName") or f"{asset}.jpg")
            tmp.mkdir(parents=True, exist_ok=True)
            async with self._session().get(f"{url}/api/assets/{asset}/original", headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=600)) as resp:
                if resp.status != 200:
                    return False, "Immich lämnade inte ut originalet"
                with path.open("wb") as f:
                    async for chunk in resp.content.iter_chunked(1 << 20):
                        f.write(chunk)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError) as exc:
            log.warning("immich original %s: %s", asset, exc)
            return False, "Immich svarar inte"
        return await self._drive.put(path, name)

    def _session(self) -> aiohttp.ClientSession:
        if self.proxy_session is None:
            # Bodies pass through as the server sent them (compressed or not),
            # so the length and encoding headers stay true.
            self.proxy_session = aiohttp.ClientSession(auto_decompress=False,
                                                       timeout=aiohttp.ClientTimeout(total=None, sock_connect=5))
        return self.proxy_session

    async def _forward(self, request: web.Request, target: str, headers: dict, keep: frozenset,
                       name: str) -> web.StreamResponse:
        # Uploads are streamed: an N64 state is about 16 MB, past aiohttp's
        # 1 MiB limit for a body read whole. Downloads too (a song, a game).
        body = request.content if request.body_exists else None
        try:
            async with self._session().request(request.method, target, headers=headers,
                                               data=body, allow_redirects=False) as upstream:
                resp = web.StreamResponse(status=upstream.status)
                for header, value in upstream.headers.items():
                    if header.lower() in keep:
                        resp.headers[header] = value
                await resp.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
        except aiohttp.ClientError as exc:
            log.warning("%s: %s %s failed: %s", name, request.method, target, exc)
            return web.json_response({"error": "unreachable"}, status=502)

    @staticmethod
    def _picture(found) -> web.StreamResponse:
        """A cover or a poster (covers.py): its address carries its version,
        so the browser may keep it a long while too. Or an answer that was no
        picture, as it came."""
        if isinstance(found, Passed):
            return web.Response(status=found.status, body=found.body, headers=found.headers)
        found, kind = found
        headers = {"Content-Type": kind, "Cache-Control": "max-age=2592000"}
        if isinstance(found, Path):
            return web.FileResponse(found, headers=headers)
        return web.Response(body=found, headers=headers)

    async def api_images(self, _request: web.Request) -> web.Response:
        """The pictures kept on the disk: {enabled, files, bytes, max_bytes,
        max_px, prefetch_at, last_night}."""
        cache = self.covers.cache
        if not cache:
            return web.json_response({"enabled": False})
        icfg = self.cfg.get("images") or {}
        return web.json_response({"enabled": True, **await asyncio.to_thread(cache.stats), "max_px": self.covers.max_px,
                                  "prefetch_at": icfg.get("prefetch_at", ""), "last_night": self.covers.last_night})

    async def api_finds(self, request: web.Request) -> web.Response:
        """Covers with their names for the maze screensaver to find, the
        ones kept on the box first (covers.py finds)."""
        try:
            n = max(1, min(800, int(request.query.get("n", "40"))))
        except ValueError:
            n = 40
        return web.json_response({"finds": await self.covers.finds(n)})

    async def api_saver_preview(self, request: web.Request) -> web.Response:
        """The settings' Förhandsgranska: the screensaver up at once, as the
        kind asked for, until the next press."""
        data = await self._json(request)
        kind = data.get("kind") if data.get("kind") in ("labyrint", "eld") else "labyrint"
        idle = self.hooks.get("idle")
        if not idle:
            return web.json_response({"ok": False, "message": "ingen skärmsläckare"}, status=503)
        idle.preview(kind)
        return web.json_response({"ok": True})

    async def api_images_clear(self, _request: web.Request) -> web.Response:
        if self.covers.cache:
            await asyncio.to_thread(self.covers.cache.clear)
        return web.json_response({"ok": True})

    async def _close_proxy_session(self, _app: web.Application) -> None:
        if self.proxy_session is not None:
            await self.proxy_session.close()
        await self.covers.close()

    async def api_jellyfin(self, request: web.Request) -> web.Response:
        """Who the Musik pages play as: {ok, user_id, user} or {ok: false, error}."""
        cfg = self.cfg.get("jellyfin") or {}
        url, key, wanted = cfg.get("url", ""), cfg.get("api_key", ""), cfg.get("user", "")
        if not url or not key:
            return web.json_response({"ok": False, "error": "no_key"})
        cache_key = (url, key, wanted)
        if self._jellyfin_user and self._jellyfin_user[0] == cache_key:
            user = self._jellyfin_user[1]
        else:
            try:
                # The shared session leaves bodies compressed (for the proxy);
                # this one is read here, so ask for it plain.
                async with self._session().get(url.rstrip("/") + "/Users",
                                               headers={"Authorization": jellyfin.auth_header(key),
                                                        "Accept-Encoding": "identity"},
                                               timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status in (401, 403):
                        return web.json_response({"ok": False, "error": "auth"})
                    if resp.status != 200:
                        return web.json_response({"ok": False, "error": "down"})
                    users = json.loads(await resp.read())
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                log.warning("jellyfin: users: %s", exc)
                return web.json_response({"ok": False, "error": "down"})
            user = jellyfin.pick_user(users if isinstance(users, list) else [], wanted)
            if user is None:
                return web.json_response({"ok": False, "error": "no_user"})
            self._jellyfin_user = (cache_key, user)
        return web.json_response({"ok": True, "user_id": user.get("Id"), "user": user.get("Name")})

    async def api_services(self, _request: web.Request) -> web.Response:
        """Whether RomM, Jellyfin and Immich answer, and take the key: for the Tjänster
        tab. Each {state: ok | auth | down | unset, version, ...}."""
        async def ask(url: str, headers: dict) -> tuple[int, dict]:
            try:
                async with self._session().get(url, headers={**headers, "Accept-Encoding": "identity"},
                                               timeout=aiohttp.ClientTimeout(total=6)) as resp:
                    if resp.status != 200:
                        return resp.status, {}
                    data = json.loads(await resp.read())
                    return 200, data if isinstance(data, dict) else {}
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                return 0, {}

        async def check_romm() -> dict:
            cfg = self.cfg.get("romm") or {}
            url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key", "")
            if not url or not key:
                return {"state": "unset"}
            (beat, info), (me, user) = await asyncio.gather(
                ask(f"{url}/api/heartbeat", {}), ask(f"{url}/api/users/me", {"Authorization": f"Bearer {key}"}))
            version = (info.get("SYSTEM") or {}).get("VERSION")
            if me == 200:
                return {"state": "ok", "version": version, "user": user.get("username")}
            return {"state": "auth" if me in (401, 403) else "down", "version": version}

        async def check_jellyfin() -> dict:
            cfg = self.cfg.get("jellyfin") or {}
            url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key", "")
            if not url or not key:
                return {"state": "unset"}
            code, info = await ask(f"{url}/System/Info", {"Authorization": jellyfin.auth_header(key)})
            if code != 200:
                return {"state": "auth" if code in (401, 403) else "down"}
            return {"state": "ok", "version": info.get("Version"), "server": info.get("ServerName")}

        async def check_immich() -> dict:
            cfg = self.cfg.get("immich") or {}
            url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key", "")
            if not url or not key:
                return {"state": "unset"}
            (vc, version), (me, user) = await asyncio.gather(
                ask(f"{url}/api/server/version", {}), ask(f"{url}/api/users/me", {"x-api-key": key}))
            v = ".".join(str(version.get(k)) for k in ("major", "minor", "patch")) if vc == 200 else None
            if me != 200:
                return {"state": "auth" if me in (401, 403) else "down", "version": v}
            users = [user.get("name") or user.get("email")]
            if cfg.get("partner_api_key"):
                pc, partner = await ask(f"{url}/api/users/me", {"x-api-key": cfg["partner_api_key"]})
                users.append((partner.get("name") or partner.get("email")) if pc == 200 else "partnerns nyckel godtas inte")
            return {"state": "ok", "version": v, "user": " · ".join(users)}

        if not hasattr(self, "_drive"):
            self._drive = drive.Drive(self.cfg)
        rm, jf, im, gd = await asyncio.gather(check_romm(), check_jellyfin(), check_immich(), self._drive.status())
        return web.json_response({"romm": rm, "jellyfin": jf, "immich": im, "drive": gd})

    # ------------------------------------------------------------ API
    async def _json(self, request: web.Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="invalid JSON")
        return data if isinstance(data, dict) else {}

    async def api_status(self, request: web.Request) -> web.Response:
        return web.json_response(await self.hooks["status"](force=True))

    async def api_settings_get(self, request: web.Request) -> web.Response:
        return web.json_response(settings.describe(self.cfg))

    async def api_settings_put(self, request: web.Request) -> web.Response:
        payload = await self._json(request)
        try:
            settings.update(self.cfg, payload)
        except (ValueError, TypeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        await self.hooks["config_changed"]()
        await self.broadcast(self.config_message())
        return web.json_response(settings.describe(self.cfg))

    async def api_wifi_networks(self, request: web.Request) -> web.Response:
        return web.json_response(await sysinfo.wifi_networks(rescan=request.query.get("rescan") == "1"))

    async def api_wifi_saved(self, _request: web.Request) -> web.Response:
        """The saved networks by their connections' names (what Glöm takes)."""
        return web.json_response(sorted((await sysinfo.wifi_saved()).values(), key=str.casefold))

    async def api_wifi_auto(self, _request: web.Request) -> web.Response:
        """Listen anew and join the preferred saved network in range, if none
        is joined (Meny's and the home page's Wi-Fi): {networks, joined}."""
        nets, joined = await sysinfo.wifi_auto()
        hook = self.hooks.get("network_changed")
        if joined and callable(hook):
            await hook()
        return web.json_response({"networks": nets, "joined": joined})

    async def api_wifi_connect(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        ok, msg = await sysinfo.wifi_connect(str(data.get("ssid", "")), data.get("password") or None)
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_wifi_compare(self, request: web.Request) -> web.Response:
        # Another Wi-Fi card measured against the one in use, on the same
        # network, without moving the box off it (wifitest.py). Takes a while.
        return web.json_response(await wifitest.compare())

    async def api_wifi_add(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        try:
            priority = max(-100, min(100, int(data.get("priority", 10))))   # higher wins when several are in range
        except (TypeError, ValueError):
            priority = 10
        ok, msg = await sysinfo.wifi_add(str(data.get("ssid", "")).strip(), data.get("password") or None,
                                         bool(data.get("hidden")), priority)
        if not ok:
            return web.json_response({"ok": ok, "message": msg}, status=400)
        # Saved; with connect, joined now if it is in range (Spara och anslut).
        joined = False
        if data.get("connect"):
            joined, _ = await sysinfo.wifi_up(str(data.get("ssid", "")).strip())
        return web.json_response({"ok": True, "joined": joined, "message": msg})

    async def api_wifi_forget(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        ok, msg = await sysinfo.wifi_forget(str(data.get("ssid", "")))
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_bt_devices(self, request: web.Request) -> web.Response:
        return web.json_response(await sysinfo.bluetooth_devices())

    async def api_bt_scan(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        seconds = max(3, min(int(data.get("seconds", 8)), 30))
        return web.json_response(await sysinfo.bluetooth_scan(seconds))

    async def api_bt_pair(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        ok, msg = await sysinfo.bluetooth_pair(str(data.get("mac", "")).upper())
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_bt_action(self, request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action not in ("connect", "disconnect", "remove", "trust"):
            raise web.HTTPNotFound()
        data = await self._json(request)
        ok, msg = await sysinfo.bluetooth_simple(action, str(data.get("mac", "")).upper())
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_cec(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        try:
            await self.hooks["cec"](str(data.get("command", "")))
        except Exception as exc:
            return web.json_response({"ok": False, "message": str(exc)}, status=400)
        return web.json_response({"ok": True})

    async def api_toast(self, request: web.Request) -> web.Response:
        """A toast from the settings page, drawn by the overlay like every other."""
        data = await self._json(request)
        for event in self.router.handle({**data, "type": "toast"}):
            await self.broadcast(event)
        return web.json_response({"ok": True})

    async def api_home(self, _request: web.Request) -> web.Response:
        """B on the settings page, with nowhere further up: the home page, as Home held."""
        await self.broadcast({"type": "event", "name": "home"})
        return web.json_response({"ok": True})

    async def api_input_events(self, request: web.Request) -> web.Response:
        from .gamepad import TRACE
        since = float(request.query.get("since", "0"))
        return web.json_response([ev for ev in TRACE if ev["t"] > since])

    async def api_cec_trace(self, request: web.Request) -> web.Response:
        return web.Response(text=self.hooks["cec_trace"](), content_type="text/plain")

    async def api_cec_topology(self, request: web.Request) -> web.Response:
        return web.Response(text=await self.hooks["cec_topology"](), content_type="text/plain")

    async def api_cec_raw(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        args = data.get("args")
        if isinstance(args, str):
            args = args.split()
        try:
            out = await self.hooks["cec_raw"](list(args or []))
        except Exception as exc:
            return web.json_response({"ok": False, "message": str(exc)}, status=400)
        return web.json_response({"ok": True, "output": out})

    async def api_system(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        ok, msg = await self.hooks["system_action"](str(data.get("action", "")))
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_logs(self, request: web.Request) -> web.Response:
        unit = request.query.get("unit", "pioneer-tv-daemon")
        if unit == "chromium":
            path = Path((self.cfg.get("chromium") or {}).get("log_file") or "/home/pi/.pioneer-tv/chromium.log")
            try:
                lines = path.read_text(errors="replace").splitlines()[-int(request.query.get("lines", "200")):]
                return web.Response(text="\n".join(lines) or "(tom)", content_type="text/plain")
            except OSError as exc:
                return web.Response(text=f"Ingen Chromium-logg: {exc}", content_type="text/plain")
        if unit not in ("pioneer-tv-daemon", "pioneer-tv-display", "pioneer-tv-update", "bluetooth", "NetworkManager", "tailscaled"):
            raise web.HTTPBadRequest(text="unknown unit")
        lines = max(10, min(int(request.query.get("lines", "120")), 1000))
        _, out = await sysinfo.run("journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso", timeout=10)
        return web.Response(text=out, content_type="text/plain")

    async def api_update_check(self, request: web.Request) -> web.Response:
        return web.json_response(await updater.check(fetch=request.query.get("fetch", "1") != "0"))

    async def api_update_start(self, request: web.Request) -> web.Response:
        data = await self._json(request)
        ok, msg = await updater.start(force=bool(data.get("force")))
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)

    async def api_update_status(self, request: web.Request) -> web.Response:
        return web.json_response(await updater.status())

    # Games in RetroArch (games.py): which consoles and what is playing, and
    # play / resume / save_point / quit (the overlay's pause panel).
    async def api_games_status(self, request: web.Request) -> web.Response:
        games = self.hooks.get("games")
        return web.json_response(games.status() if games else {"platforms": [], "state": "idle", "game": None})

    async def api_games_point_picture(self, request: web.Request) -> web.Response:
        """A save point's picture, of the game being played (Fler lägen)."""
        games = self.hooks.get("games")
        path = games.point_file(request.match_info["point"], ".png") if games else None
        if not path:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "max-age=86400"})

    async def api_games_action(self, request: web.Request) -> web.Response:
        games = self.hooks.get("games")
        if not games:
            return web.json_response({"ok": False, "message": "inte tillgängligt"}, status=503)
        action = request.match_info["action"]
        data = await self._json(request) if request.can_read_body else {}
        if action == "play":
            try:
                rom = int(data.get("rom"))
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "message": "rom saknas"}, status=400)
            ok, msg = await games.play(rom)
            if ok:
                await self.quiet("ett spel")
        elif action == "resume":
            point = data.get("point")
            ok, msg = await games.resume(str(data.get("load", "auto")), str(point) if point is not None else None)
        elif action == "save_point":
            ok, msg = await games.save_point()
            return web.json_response({"ok": ok, "message": msg, "points": games.points()}, status=200 if ok else 409)
        elif action == "pause":
            await games.hold()
            ok, msg = True, ""
        elif action == "quit":
            await games.quit()
            ok, msg = True, ""
        else:
            return web.json_response({"ok": False, "message": "okänd åtgärd"}, status=404)
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 409)

    # Films and series in mpv (video.py): what plays, and play / stop.
    async def api_video_status(self, request: web.Request) -> web.Response:
        video = self.hooks.get("video")
        status = video.status() if video else {"state": "idle", "item": None}
        # ?key=<series or film id>: the sound and subtitles chosen last time.
        if video and request.query.get("key"):
            status["choice"] = video.choice(request.query["key"])
        return web.json_response(status)

    async def api_video_action(self, request: web.Request) -> web.Response:
        video = self.hooks.get("video")
        if not video:
            return web.json_response({"ok": False, "message": "inte tillgängligt"}, status=503)
        action = request.match_info["action"]
        data = await self._json(request) if request.can_read_body else {}
        if action == "play":
            def index(name: str) -> int | None:
                try:
                    return int(data[name]) if data.get(name) is not None else None
                except (TypeError, ValueError):
                    return None
            try:
                start = float(data.get("start") or 0)
            except (TypeError, ValueError):
                start = 0.0
            if data.get("source") == "immich":
                ok, msg = await video.play_immich(str(data.get("id") or ""), str(data.get("name") or ""))
            else:
                ok, msg = await video.play(str(data.get("id") or ""), start, index("audio"), index("subtitle"))
            if ok:
                await self.quiet("en film")
        elif action in ("seek", "to"):
            try:
                value = float(data.get("by" if action == "seek" else "at") or 0)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "message": "okänd tid"}, status=400)
            await (video.seek(value) if action == "seek" else video.to(value))
            ok, msg = True, ""
        elif action == "stop":
            await video.stop()
            ok, msg = True, ""
        elif action == "resume":
            await video.resume()
            ok, msg = True, ""
        elif action == "toggle":
            return web.json_response({"ok": True, "paused": await video.toggle()})
        elif action == "track":
            ok, msg = await video.track(str(data.get("kind") or ""), data.get("id"))
        elif action == "find_subtitles":
            ok, found = await video.find_subtitles()
            return web.json_response({"ok": ok, "found": found} if ok else {"ok": False, "message": found})
        elif action == "fetch_subtitle":
            ok, got = await video.fetch_subtitle(str(data.get("id") or ""))
            return web.json_response({"ok": ok, **got} if ok else {"ok": False, "message": got})
        else:
            return web.json_response({"ok": False, "message": "okänd åtgärd"}, status=404)
        return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 409)

    # ------------------------------------------------------------ the channels' schedule
    async def api_channels(self, _request: web.Request) -> web.Response:
        """What is on now and next on the home page's live channels (schedule.py),
        by the channel its tile opens: {"svt1": {now, next}, ...}."""
        slugs = [s for svc in self.cfg.get("services", []) if svc.get("row") == "live" and (s := schedule.slug(svc.get("url", "")))]
        if not hasattr(self, "_schedule"):
            self._schedule = schedule.Schedule()
        return web.json_response(await self._schedule.get(slugs))

    # ------------------------------------------------------------ music
    async def quiet(self, why: str) -> None:
        """Something else plays now: the music (audio.py) stops."""
        audio = self.hooks.get("audio")
        if audio and audio.active():
            await audio.stop(why)

    async def api_audio_status(self, _request: web.Request) -> web.Response:
        audio = self.hooks.get("audio")
        return web.json_response(audio.status() if audio else {"state": "idle"})

    async def api_audio_action(self, request: web.Request) -> web.Response:
        """play {queue, index} (songs from Jellyfin), toggle, pause, resume, seek {by}, to {at}, next, prev, stop,
        shuffle (Blanda on or off), repeat (Upprepa: off, all, one), jump {index} (a song of the queue)."""
        audio = self.hooks.get("audio")
        if not audio:
            return web.json_response({"ok": False, "message": "inte tillgängligt"}, status=503)
        action = request.match_info["action"]
        data = await self._json(request) if request.can_read_body else {}
        ok, msg = True, ""
        if action == "play":
            for other in ("video", "games"):
                hook = self.hooks.get(other)
                if hook and hook.state not in ("idle", "held"):
                    return web.json_response({"ok": False, "message": "något annat spelas"}, status=409)
            ok, msg = await audio.play(data.get("queue") or [], data.get("index") or 0)
        elif action in ("seek", "to"):
            try:
                value = float(data.get("by" if action == "seek" else "at") or 0)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "message": "okänd tid"}, status=400)
            await (audio.seek(value) if action == "seek" else audio.to(value))
        elif action in ("toggle", "pause", "resume", "next", "prev", "stop"):
            await getattr(audio, action)()
        elif action == "jump":
            try:
                await audio.jump(int(data.get("index")))
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "message": "okänd låt"}, status=400)
        elif action == "shuffle":
            await audio.toggle_shuffle()
        elif action == "repeat":
            await audio.cycle_repeat()
        else:
            return web.json_response({"ok": False, "message": "okänd åtgärd"}, status=404)
        return web.json_response({"ok": ok, "message": msg, **audio.status()}, status=200 if ok else 409)

    # ------------------------------------------------------------ run
    async def run(self) -> None:
        # The extension keeps a WebSocket open for as long as Chromium runs, and
        # aiohttp's cleanup waits up to a minute for open connections: every
        # daemon restart took 40 s. Close our sockets ourselves and give the
        # rest a few seconds.
        runner = web.AppRunner(self.app, access_log=None, shutdown_timeout=3.0)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        log.info("listening on http://%s:%d (ws at /ws)", self.host, self.port)
        # daemon.remote_hosts: addresses to listen on as well, as the box's
        # Tailscale address, for the remote on a phone (/fjarr).
        for host in self.cfg["daemon"].get("remote_hosts") or []:
            try:
                await web.TCPSite(runner, host, self.port).start()
                log.info("listening on http://%s:%d too", host, self.port)
            except OSError as exc:
                log.warning("cannot listen on %s: %s", host, exc)
        try:
            await asyncio.Future()
        finally:
            for ws in list(self.clients):
                try:
                    await asyncio.wait_for(ws.close(code=1001, message=b"daemon restarting"), 1)
                except Exception:
                    pass
            await runner.cleanup()
