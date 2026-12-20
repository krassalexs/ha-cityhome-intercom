"""Authenticated, per-entry bridge. No CityHome credentials leave HA."""

import asyncio
import hashlib
import hmac
import json
import re
from datetime import timedelta
from time import time

from aiohttp import web
from homeassistant.components import persistent_notification, webhook
from homeassistant.helpers.event import async_track_time_interval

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
        self.desired = None
        self.next_attempt = 0
        self.failures = 0
        self.last_seen = None
        self.last_push = None
        self.last_registration = None
        self.mode = None
        self.token_ready = None
        self.listener = None
        self.firebase_ok = None
        self.firebase_at = None
        self.registered = None
        self.callbacks = set()

    @property
    def online(self):
        return self.last_seen is not None and time() - self.last_seen < 2400

    def notify(self):
        for cb in tuple(self.callbacks):
            cb()

    async def reconcile(self, hass):
        """Called under lock. Never retry a door command or silently renew consent."""
        if self.desired is None or time() < self.next_attempt:
            return 0
        try:
            await self.entry.runtime_data.api.register_push(self.desired)
        except CityHomeAuthError:
            self.entry.async_start_reauth(hass)
            self.registered = False
            self.next_attempt = float("inf")
            return 401
        except CityHomeError:
            self.failures += 1
            self.registered = False
            self.next_attempt = time() + min(900, 60 * 2 ** min(4, self.failures - 1))
            return 502
        self.bound = self.desired
        self.failures = 0
        self.registered = bool(self.bound)
        if self.bound:
            self.last_registration = int(time())
            self.next_attempt = time() + 86400
        else:
            self.desired = None
            self.next_attempt = 0
            self.mode = None
            self.token_ready = None
        return 0

    async def tick(self, hass):
        self.notify()
        async with self.lock:
            if (
                self.desired is not None
                and (self.online or not self.desired)
                and time() >= self.next_attempt
            ):
                await self.reconcile(hass)
                self.notify()

    async def handle(self, hass, hook, request):
        if request.content_length is None or request.content_length > 65536:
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
        now = int(time())
        if not -5 <= now - stamp <= 30:
            return web.Response(status=409)
        self.seen = {k: v for k, v in self.seen.items() if now - v <= 40}
        if uid in self.seen or action == "test":
            return web.Response(text="OK")
        if action == "push":
            payload = msg.get("push")
            if not isinstance(payload, dict) or not isinstance(
                payload.get("data"), dict
            ):
                return web.Response(status=400)
            data = payload["data"]
            sent = payload.get("sent_time")
            # The signed envelope is fresh even if FCM delivered an old message.
            ringing = (
                "server" in data
                and data.get("action") != "newAddress"
                and type(sent) is int
                and -5000 <= int(time() * 1000) - sent <= 30000
            )
            self.seen[uid] = now
            self.last_seen = self.last_push = now
            hass.bus.async_fire(
                f"{DOMAIN}_push",
                {
                    **payload,
                    "entry_id": self.entry.entry_id,
                    "source": "fcm",
                    "incoming_call": ringing,
                },
            )
            if ringing:
                self.emit("fcm")
            self.notify()
            return web.Response(text="OK")
        if action in ("call", "local"):
            # Never queue an incoming call behind a slow registration request.
            self.seen[uid] = now
            self.last_seen = now
            if action == "call":
                self.last_push = now
            self.notify()
            self.emit("fcm" if action == "call" else "cityhome_android")
            return web.Response(text="OK")
        if action not in ("register", "unlink", "heartbeat"):
            return web.Response(status=400)
        mode = msg.get("mode") if action == "heartbeat" else "fcm"
        token = msg.get("token", "") if action != "unlink" else ""
        if (
            mode not in ("local", "fcm")
            or not isinstance(token, str)
            or (token and not re.fullmatch("[!-~]{16,1023}", token))
            or (action == "register" and not token)
            or (mode == "local" and token)
        ):
            return web.Response(status=400)
        async with self.lock:
            if uid in self.seen:
                return web.Response(text="OK")
            self.seen[uid] = now
            self.last_seen = now
            self.mode = mode
            self.listener = msg.get("listener") is True if mode == "local" else None
            self.token_ready = bool(token) if mode == "fcm" else None
            if action == "heartbeat" and mode == "fcm":
                checked = msg.get("firebase_at")
                if (
                    type(checked) is int
                    and now - 7200 < checked <= now + 5
                    and type(msg.get("firebase_ok")) is bool
                ):
                    self.firebase_ok = msg["firebase_ok"]
                    self.firebase_at = checked
                else:
                    self.firebase_ok = None
            pushed = msg.get("last_push")
            if (
                mode == "fcm"
                and type(pushed) is int
                and (self.last_push or 0) < pushed <= now + 5
            ):
                self.last_push = pushed
            if mode == "local":
                self.desired = None
                self.registered = None
            elif token or action == "unlink":
                if self.desired != token or action != "heartbeat":
                    self.next_attempt = 0
                    self.failures = 0
                self.desired = token
                error = await self.reconcile(hass)
                if error:
                    self.seen.pop(uid, None)
                    if action == "register":
                        # Only an acknowledged initial pairing enables automatic retries.
                        self.desired = None
                    self.notify()
                    return web.Response(status=error)
            self.notify()
            return web.Response(text="OK")


def install(hass, entry):
    def fallback(source):
        hass.bus.async_fire(
            f"{DOMAIN}_event",
            {
                "entry_id": entry.entry_id,
                "event_type": "incoming_call",
                "source": source,
            },
        )
        persistent_notification.async_create(
            hass,
            "Входящий вызов с домофона",
            title="CityHome",
            notification_id=f"cityhome_call_{entry.entry_id}",
        )

    relay = Relay(entry, fallback)
    webhook.async_register(
        hass,
        DOMAIN,
        "CityBridge",
        relay.hook,
        relay.handle,
        allowed_methods=["POST"],
        local_only=False,
    )
    entry.async_on_unload(lambda: webhook.async_unregister(hass, relay.hook))

    async def tick(now):
        await relay.tick(hass)

    entry.async_on_unload(async_track_time_interval(hass, tick, timedelta(minutes=1)))
    return relay


class StatusMixin:
    _attr_should_poll = False

    def __init__(self, entry, key, title):
        self.relay = entry.runtime_data.relay
        self.key = key
        self._attr_name = "CityBridge " + title
        self._attr_unique_id = f"{entry.entry_id}_bridge_{key}"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.relay.callbacks.add(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.relay.callbacks.discard(self.async_write_ha_state)
        )
