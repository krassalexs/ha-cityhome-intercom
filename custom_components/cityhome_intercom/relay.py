"""Authenticated, per-entry bridge. No CityHome credentials leave HA."""

import asyncio
import hashlib
import hmac
import json
import re
from time import time

from aiohttp import web
from homeassistant.components import webhook

from .const import DOMAIN
from .exceptions import CityHomeAuthError, CityHomeError


class Relay:
    def __init__(self, entry, emit):
        self.entry = entry
        self.emit = emit
        self.key = entry.options["relay_key"].encode("ascii")
        self.hook = hashlib.sha256(self.key).hexdigest()
        self.seen = {}
        self.lock = asyncio.Lock()
        self.bound = None

    async def handle(self, hass, hook, request):
        if request.content_length is None or request.content_length > 4096:
            return web.Response(status=400)
        raw = await request.read()
        signature = hmac.new(self.key, raw, "sha256").hexdigest()
        if not hmac.compare_digest(
            signature.encode(), request.headers.get("X-City-Signature", "").encode()
        ):
            return web.Response(status=403)
        try:
            msg = json.loads(raw)
            stamp = msg["time"]
            uid = msg["id"]
            action = msg["action"]
            if (
                not isinstance(uid, str)
                or not re.fullmatch("[a-f0-9]{64}", uid)
                or type(stamp) is not int
            ):
                raise ValueError
        except (ValueError, TypeError, KeyError, RecursionError):
            return web.Response(status=400)
        async with self.lock:
            now = int(time())
            if not -5 <= now - stamp <= 30:
                return web.Response(status=409)
            self.seen = {k: v for k, v in self.seen.items() if now - v <= 40}
            if uid in self.seen:
                return web.Response(text="OK")
            if action == "test":
                return web.Response(text="OK")
            if action in ("call", "local"):
                self.emit("fcm" if action == "call" else "cityhome_android")
            elif action in ("register", "unlink"):
                token = msg.get("token", "")
                if action == "register" and (
                    not isinstance(token, str)
                    or not re.fullmatch("[!-~]{16,1023}", token)
                ):
                    return web.Response(status=400)
                if action == "unlink":
                    token = ""
                if token != self.bound:
                    try:
                        await self.entry.runtime_data.api.register_push(token)
                    except CityHomeAuthError:
                        self.entry.async_start_reauth(hass)
                        return web.Response(status=401)
                    except CityHomeError:
                        return web.Response(status=502)
                    self.bound = token
            else:
                return web.Response(status=400)
            self.seen[uid] = now
            return web.Response(text="OK")


def install(entity):
    relay = Relay(entity.entry, entity.incoming)
    webhook.async_register(
        entity.hass,
        DOMAIN,
        "CityBridge",
        relay.hook,
        relay.handle,
        allowed_methods=["POST"],
        local_only=False,
    )
    entity.async_on_remove(lambda: webhook.async_unregister(entity.hass, relay.hook))
