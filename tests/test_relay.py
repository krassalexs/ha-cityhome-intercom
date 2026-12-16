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
