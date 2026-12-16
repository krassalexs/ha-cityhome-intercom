import hashlib
import hmac
import json
from time import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.cityhome_intercom.relay import Relay


@pytest.mark.asyncio
async def test_relay():
    entry = MagicMock(options={"relay_key": "ab" * 24})
    api = entry.runtime_data.api
    api.register_push = AsyncMock()
    emit = MagicMock()
    relay = Relay(entry, emit)

    async def send(action, i, age=0, sign=True):
        body = json.dumps(
            {
                "id": f"{i:064x}",
                "time": int(time()) - age,
                "action": action,
                "token": "z" * 28,
            }
        ).encode()
        sig = hmac.new(relay.key, body, hashlib.sha256).hexdigest()
        req = MagicMock(
            content_length=len(body),
            headers={"X-City-Signature": sig if sign else "bad"},
            read=AsyncMock(return_value=body),
        )
        return await relay.handle(None, relay.hook, req)

    assert (await send("call", 1, sign=False)).status == 403
    assert (await send("call", 2, age=60)).status == 409
    assert (await send("test", 3)).text == "OK"
    assert (await send("openDoor", 4)).status == 400
    assert (await send("register", 5)).text == "OK"
    api.register_push.assert_awaited_once_with("z" * 28)
    emit.assert_not_called()
    for _ in range(2):
        assert (await send("call", 6)).text == "OK"
    emit.assert_called_once_with("fcm")
    assert (await send("unlink", 7)).text == "OK"
    api.register_push.assert_awaited_with("")
    assert (await send("local", 8)).text == "OK"
    emit.assert_called_with("cityhome_android")


@pytest.mark.asyncio
async def test_monitor(monkeypatch):
    from custom_components.cityhome_intercom import binary_sensor, button, sensor
    from custom_components.cityhome_intercom import relay as module
    from custom_components.cityhome_intercom.exceptions import (
        CityHomeAuthError,
        CityHomeError,
    )

    now = 1700000000
    monkeypatch.setattr(module, "time", lambda: now)
    entry = MagicMock(options={"relay_key": "ab" * 24})
    relay = Relay(entry, MagicMock())
    entry.runtime_data.relay = relay
    api = entry.runtime_data.api
    api.register_push = AsyncMock(
        side_effect=[CityHomeError(), None, None, None, CityHomeAuthError()]
    )
    uid = 0

    async def beat(token="a" * 24, mode="fcm", **extra):
        nonlocal uid
        uid += 1
        data = {
            "action": "heartbeat",
            "time": now,
            "id": f"{uid:064x}",
            "token": token,
            "mode": mode,
            **extra,
        }
        body = json.dumps(data).encode()
        sig = hmac.new(relay.key, body, hashlib.sha256).hexdigest()
        req = MagicMock(
            content_length=len(body),
            headers={"X-City-Signature": sig},
            read=AsyncMock(return_value=body),
        )
        return (await relay.handle(None, relay.hook, req)).status

    online = binary_sensor.BridgeStatus(entry, "online", "HA")
    push = sensor.BridgeTime(entry, "last_push", "Push")
    repair = button.Repair(entry, "renew", "Renew")
    assert not online.is_on
    assert await beat() == 502
    assert online.is_on and relay.token_ready and not relay.registered
    assert repair.available
    now += 59
    await relay.tick(None)
    assert api.register_push.await_count == 1
    now += 1
    await relay.tick(None)
    assert relay.registered and api.register_push.await_count == 2
    assert await beat(last_push=now - 20, firebase_ok=True, firebase_at=now) == 200
    assert relay.firebase_ok and push.native_value.timestamp() == now - 20
    assert api.register_push.await_count == 2
    now += 2401
    await relay.tick(None)
    assert not online.is_on and not repair.available
    assert await beat("b" * 24) == 200
    api.register_push.assert_awaited_with("b" * 24)
    now += 86401
    assert await beat("b" * 24) == 200
    assert api.register_push.await_count == 4
    assert await beat("c" * 24) == 401
    entry.async_start_reauth.assert_called_once()
    assert await beat("", mode="local", listener=True) == 200
    assert relay.listener and not repair.available
    now += 100
    await relay.tick(None)
    assert api.register_push.await_count == 5


@pytest.mark.asyncio
async def test_call_during_registration_and_unlink():
    import asyncio

    entry = MagicMock(options={"relay_key": "ab" * 24})
    start = asyncio.Event()
    release = asyncio.Event()

    async def slow(token):
        start.set()
        await release.wait()

    entry.runtime_data.api.register_push = AsyncMock(side_effect=slow)
    emit = MagicMock()
    relay = Relay(entry, emit)

    async def send(action, i):
        data = {
            "action": action,
            "id": f"{i:064x}",
            "time": int(time()),
            "mode": "fcm",
            "token": "x" * 24,
        }
        raw = json.dumps(data).encode()
        sig = hmac.new(relay.key, raw, hashlib.sha256).hexdigest()
        req = MagicMock(
            content_length=len(raw),
            headers={"X-City-Signature": sig},
            read=AsyncMock(return_value=raw),
        )
        return await relay.handle(None, relay.hook, req)

    async with asyncio.timeout(2):
        task = asyncio.create_task(send("heartbeat", 1))
        await start.wait()
        assert (await send("call", 2)).status == 200
        emit.assert_called_once_with("fcm")
        release.set()
        await task
        assert (await send("unlink", 3)).status == 200
        assert not relay.desired
        await relay.tick(None)
        assert entry.runtime_data.api.register_push.await_count == 2
