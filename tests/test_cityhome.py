"""Run with python -m pytest in a Home Assistant development environment."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)

from custom_components.cityhome_intercom import (
    async_setup_entry,
    binary_sensor,
    button,
    camera,
    config_flow,
    coordinator,
    event,
    image,
    media,
    preview,
    sensor,
)
from custom_components.cityhome_intercom.api import IntercomAPI
from custom_components.cityhome_intercom.exceptions import CityHomeResponseError

pytestmark = pytest.mark.asyncio


def client(status, body=None):
    session = MagicMock()
    session.post.return_value.__aenter__.return_value = SimpleNamespace(
        status=status, json=AsyncMock(return_value=body)
    )
    api = IntercomAPI(session)
    api.set_token("test")
    return api


@pytest.mark.parametrize(
    "status,body,error",
    [
        (503, None, "cannot_connect"),
        (200, {}, "confirmation_failed"),
        (200, {"data": {"accessToken": ""}}, "confirmation_failed"),
        (200, {"error": "rejected"}, "confirmation_failed"),
    ],
)
async def test_failed_confirmation(status, body, error):
    flow = config_flow.IntercomFlowHandler()
    flow._api = client(status, body)
    flow.async_show_form = MagicMock()
    flow.async_create_entry = MagicMock()
    await flow.async_step_confirm({"confirm_code": "1234"})
    assert flow.async_show_form.call_args.kwargs["errors"] == {"base": error}
    flow.async_create_entry.assert_not_called()


async def test_reauth():
    flow = config_flow.IntercomFlowHandler()
    flow._api = client(200, {"data": {"accessToken": "new"}})
    flow._phone_number = "123"
    flow._reauth_entry = MagicMock()
    flow.async_update_reload_and_abort = MagicMock()
    await flow.async_step_confirm({"confirm_code": "1234"})
    assert (
        flow.async_update_reload_and_abort.call_args.kwargs["data_updates"][
            "access_token"
        ]
        == "new"
    )


@pytest.mark.parametrize(
    "status,error", [(401, ConfigEntryAuthFailed), (503, ConfigEntryNotReady)]
)
async def test_setup_failure(status, error):
    entry = MagicMock(
        data={"access_token": "test"},
        state=ConfigEntryState.SETUP_IN_PROGRESS,
        pref_disable_polling=False,
        options={},
    )
    with (
        patch(
            "custom_components.cityhome_intercom.async_get_clientsession",
            return_value=client(status).session,
        ),
        pytest.raises(error),
    ):
        await async_setup_entry(MagicMock(), entry)


async def test_invalid_camera_list():
    with pytest.raises(CityHomeResponseError):
        await client(200, {"data": {}}).get_cameras_list()


async def test_camera_id_and_url():
    cam = camera.IntercomCamera(7, "A", "https://example.org")
    assert cam.unique_id == "7"
    assert cam.name == "Камера A"
    assert await cam.stream_source() == "https://example.org/index.fmp4.m3u8?token="


async def test_door():
    api = client(204)
    door = button.IntercomDoor(api, None, 1, 2, 3, "entrance", "A")
    assert door.unique_id == "1_2_3"
    await door.async_press()
    api.session.post.assert_called_once()
    request = api.session.post.call_args.kwargs
    assert request["json"] == {"domophoneId": 2, "doorId": 3}
    assert request.get("ssl", True) is True
    assert request["timeout"].total == 15


async def test_door_failure_no_retry():
    api = client(503)
    with pytest.raises(HomeAssistantError):
        await button.IntercomDoor(api, None, 1, 2, 3, "entrance", "A").async_press()
    api.session.post.assert_called_once()


async def test_cache():
    snap = preview.Preview("url")
    with patch.object(preview, "extract_frame", side_effect=[b"jpeg", None]) as get:
        assert await asyncio.gather(snap.image(), snap.image()) == [b"jpeg", b"jpeg"]
        get.assert_awaited_once()
        assert await snap.image(320) == b"jpeg"
        assert get.await_count == 2


@pytest.mark.parametrize("cancel", [False, True])
async def test_cleanup(cancel):
    proc = MagicMock(returncode=None)
    proc.communicate = AsyncMock(
        side_effect=[asyncio.CancelledError if cancel else TimeoutError, (b"", None)]
    )
    with (
        patch.object(asyncio, "create_subprocess_exec", return_value=proc),
        pytest.raises(asyncio.CancelledError if cancel else TimeoutError),
    ):
        await preview.extract_frame("url", 640)
    proc.kill.assert_called_once()
    assert proc.communicate.await_count == 2


async def test_numeric_id_migration():
    entry = SimpleNamespace(
        entry_id="entry",
        runtime_data=SimpleNamespace(cameras=MagicMock(data=[])),
        async_on_unload=MagicMock(),
    )
    old = SimpleNamespace(domain="camera", unique_id=12, entity_id="camera.old")
    registry = MagicMock()
    registry.async_get_entity_id.return_value = None
    with (
        patch.object(camera.er, "async_get", return_value=registry),
        patch.object(camera.er, "async_entries_for_config_entry", return_value=[old]),
    ):
        await camera.async_setup_entry(None, entry, MagicMock())
    registry.async_update_entity.assert_called_once_with(
        "camera.old", new_unique_id="12"
    )


async def test_unresponsive_ffmpeg():
    proc = MagicMock(returncode=None)
    blocked = asyncio.Event()

    async def communicate():
        if proc.returncode is None:
            await blocked.wait()
        return b"", None

    def kill():
        proc.returncode = -9

    proc.communicate = communicate
    proc.kill.side_effect = kill
    with (
        patch.object(asyncio, "create_subprocess_exec", return_value=proc),
        patch.object(preview, "FRAME_TIMEOUT", 0.01),
    ):
        async with asyncio.timeout(1):
            assert await preview.Preview("url").image() is None
    proc.kill.assert_called_once()


async def test_separate_accounts():
    session = MagicMock()
    one, two = IntercomAPI(session), IntercomAPI(session)
    one.set_token("one")
    two.set_token("two")
    assert one.headers["Authorization"] == "Bearer one"
    assert two.headers["Authorization"] == "Bearer two"
    assert "Authorization" not in IntercomAPI(session).headers


async def test_empty_responses():
    api = client(204)
    assert await api.get_address_list() == []
    assert await api.get_cameras_list() == []
    assert await api.rows("address/plog") == []
    await api.ping()
    with pytest.raises(CityHomeResponseError):
        await api.confirm_code("x", "y", "z")


async def test_tree():
    api = client(404)
    cam = {"id": 7, "name": "A", "url": "https://example.org"}
    api.session.post.side_effect = [
        api.session.post.return_value,
        client(
            200,
            {
                "data": {
                    "childGroups": [
                        {"cameras": [cam], "childGroups": [{"cameras": [cam]}]}
                    ]
                }
            },
        ).session.post.return_value,
    ]
    assert await api.get_cameras_list() == [cam]


@pytest.mark.parametrize(
    "kind,mode,path,key",
    [
        ("flussonic", "fmp4", "index.fmp4.m3u8", "token"),
        ("sesameware", "mpegts", "index.m3u8", "token"),
        ("nimble", "", "playlist.m3u8", "wmsAuthSign"),
    ],
)
async def test_dvr(kind, mode, path, key):
    cam = {
        "url": "https://example.org/1/",
        "token": "a+b=",
        "serverType": kind,
        "hlsMode": mode,
    }
    assert (
        await media.resolve(None, cam) == f"https://example.org/1/{path}?{key}=a%2Bb%3D"
    )
    assert (await media.resolve(None, cam, True)).endswith(f".mp4?{key}=a%2Bb%3D")


async def test_allocated_media():
    cam = {
        "url": "https://example.org/hls?cam=1",
        "token": "key=2",
        "serverType": "macroscop",
    }
    assert await media.resolve(None, cam) == cam["url"] + "&key=2"
    cam["serverType"] = "forpost"
    session = client(200, {"URL": "https://example.org/result"}).session
    assert await media.resolve(session, cam, True) == "https://example.org/result"
    assert ("Format", "JPG") in session.post.call_args.kwargs["data"]


async def test_journal():
    api = MagicMock()
    row = {
        "event": "1",
        "uuid": "one",
        "date": "2026-01-02 12:00:00",
        "detailX": {"phone": "private"},
    }
    api.rows = AsyncMock(
        side_effect=[
            [{"flatId": 1, "hasPlog": "t"}, {"flatId": 2, "hasPlog": "f"}],
            [row],
            [row, dict(row, uuid="two", event=2)],
            [row],
        ]
    )
    journal = coordinator.Journal(api)
    assert not (await journal.fetch())["new"]
    data = await journal.fetch()
    assert data["new"] == [
        {"type": "answered_call", "time": row["date"], "preview": None}
    ]
    assert "private" not in repr(data)
    assert not (await journal.fetch())["new"]
    assert sensor.last_call(data["items"]) == row["date"]


async def test_incoming():
    entry = MagicMock(options={"package": "city.app"})
    entity = event.IntercomEvents(entry)
    entity.hass = MagicMock()
    state = SimpleNamespace(
        state="call",
        attributes={
            "category": "call",
            "channel_id": "channel_calls_new",
            "package": "city.app",
            "post_time": 100000,
        },
    )
    assert event.call_stamp(state, "other", 100) is None
    assert event.call_stamp(state, "city.app", 131) is None
    with (
        patch.object(event, "time", return_value=101),
        patch.object(event.persistent_notification, "async_create") as notify,
        patch.object(entity, "async_write_ha_state"),
    ):
        for _ in range(2):
            entity.notification(SimpleNamespace(data={"new_state": state}))
        notify.assert_called_once()
        entity.hass.bus.async_fire.assert_called_once()
    state.attributes["category"] = "msg"
    assert event.call_stamp(state, "city.app", 100) is None


async def test_blocked():
    api = client(204)
    entry = MagicMock()
    entry.runtime_data.addresses.data = [
        {"houseId": 1, "doors": [{"domophoneId": 2, "doorId": 0, "blocked": "yes"}]}
    ]
    door = button.IntercomDoor(api, entry, 1, 2, 0, "entrance", "A")
    assert binary_sensor.Blocked(entry).is_on
    assert not door.available
    with pytest.raises(HomeAssistantError):
        await door.async_press()
    api.session.post.assert_not_called()


async def test_image():
    entry = MagicMock()
    entry.runtime_data.journal.data = {
        "items": [{"preview": "https://example.org/mobile/address/plogCamshot/abc-123"}]
    }
    with patch("homeassistant.components.image.get_async_client"):
        entity = image.LastImage(MagicMock(), entry)
        assert entity.path == "address/plogCamshot/abc-123"


async def test_rotation():
    data = MagicMock()
    data.cameras.data = [{"id": 7, "url": "https://example.org", "token": "old"}]
    entity = camera.IntercomCamera(7, "A", "https://example.org", data)
    entity.stream = MagicMock(source=await entity.stream_source())
    data.cameras.data = [dict(data.cameras.data[0], token="new")]
    entity._refresh()
    await entity._rotate_stream()
    entity.stream.update_source.assert_called_once_with(
        "https://example.org/index.fmp4.m3u8?token=new"
    )


async def test_setup_coordinators():
    entry = MagicMock(
        data={"access_token": "test"},
        state=ConfigEntryState.SETUP_IN_PROGRESS,
        pref_disable_polling=False,
        options={},
    )
    hass = MagicMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    with patch(
        "custom_components.cityhome_intercom.async_get_clientsession",
        return_value=client(204).session,
    ):
        assert await async_setup_entry(hass, entry)
    assert entry.runtime_data.cameras.data == []
    assert entry.runtime_data.addresses.data == []
    assert not entry.runtime_data.journal.data["enabled"]
    assert entry.runtime_data.journal.update_interval.total_seconds() == 60


async def test_unread():
    assert await client(200, {"data": {"count": 3}}).unread() == 3


async def test_options():
    flow = config_flow.Options()
    with patch.object(config_flow.Options, "config_entry", SimpleNamespace(options={})):
        form = await flow.async_step_init()
        values = form["data_schema"](
            {"source": "sensor.phone_last_notification", "package": "city.app"}
        )
        assert values["interval"] == 60
        assert (await flow.async_step_init(values))["data"]["package"] == "city.app"
        values["package"] = ""
        assert (await flow.async_step_init(values))["errors"] == {"base": "pair"}


async def test_register_push():
    api = client(204)
    await api.register_push("test_token_123456789")
    call = api.session.post.call_args
    assert call.args[0].endswith("user/registerPushToken")
    assert call.kwargs["headers"]["Authorization"] == "Bearer test"
    assert call.kwargs["json"]["pushService"] == "fcm"
