import asyncio
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import IntercomAPI
from .const import PARAM_ACCESS_TOKEN
from .coordinator import Journal, make_coordinator
from .exceptions import CityHomeAuthError
from .relay import Relay, install

PLATFORMS = [
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.IMAGE,
]


@dataclass
class CityHomeData:
    api: IntercomAPI
    addresses: DataUpdateCoordinator
    cameras: DataUpdateCoordinator
    journal: DataUpdateCoordinator | None
    health: DataUpdateCoordinator
    unread: DataUpdateCoordinator | None
    relay: Relay | None = None


async def reload_entry(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry[CityHomeData]):
    api = IntercomAPI(async_get_clientsession(hass))
    try:
        api.set_token(entry.data.get(PARAM_ACCESS_TOKEN))
    except CityHomeAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    addresses = make_coordinator(hass, entry, "addresses", 1800, api.get_address_list)
    if not entry.options.get("relay_key"):
        await addresses.async_config_entry_first_refresh()
    else:
        await addresses.async_refresh()
    cameras = make_coordinator(hass, entry, "cameras", 900, api.get_cameras_list)
    journal = None
    health = make_coordinator(hass, entry, "ping", 300, api.ping)
    unread = None
    tasks = [cameras.async_refresh(), health.async_refresh()]
    if entry.options.get("unread", False):
        unread = make_coordinator(hass, entry, "unread", 300, api.unread)
        tasks.append(unread.async_refresh())
    if entry.options.get("journal", True):
        journal = make_coordinator(
            hass, entry, "events", entry.options.get("interval", 60), Journal(api).fetch
        )
        tasks.append(journal.async_refresh())
    await asyncio.gather(*tasks)
    entry.runtime_data = CityHomeData(api, addresses, cameras, journal, health, unread)
    if entry.options.get("relay_key"):
        entry.runtime_data.relay = install(hass, entry)
    entry.async_on_unload(entry.add_update_listener(reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
