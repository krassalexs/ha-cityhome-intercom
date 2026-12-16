from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .coordinator import doors
from .exceptions import CityHomeAuthError, CityHomeError
from .relay import StatusMixin


async def async_setup_entry(hass, config_entry, async_add_entities):
    coord = config_entry.runtime_data.addresses
    added = set()
    if config_entry.runtime_data.relay:
        async_add_entities(
            [Repair(config_entry, "renew", "Обновить подписку CityHome")]
        )

    def discover():
        entities = []
        for uid, (house, door) in doors(coord.data).items():
            if uid not in added:
                added.add(uid)
                entities.append(
                    IntercomDoor(
                        config_entry.runtime_data.api,
                        config_entry,
                        house,
                        door["domophoneId"],
                        door["doorId"],
                        door.get("icon"),
                        door["name"],
                    )
                )
        if entities:
            async_add_entities(entities)

    config_entry.async_on_unload(coord.async_add_listener(discover))
    discover()


class IntercomDoor(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        api,
        entry,
        house_id: str,
        domophone_id: str,
        door_id: int,
        door_type: str,
        door_name: str,
    ):
        self._api = api
        self._entry = entry
        self._house_id = house_id
        self._domophone_id = domophone_id
        self._door_id = door_id
        self._name = door_name
        self._attr_icon = "mdi:door" if door_type == "entrance" else "mdi:gate"

    @property
    def unique_id(self):
        return f"{self._house_id}_{self._domophone_id}_{self._door_id}"

    @property
    def name(self):
        return f"Открыть {self._name}"

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.unique_id)},
            "name": self._name,
            "manufacturer": "Город Телеком",
            "model": "CityHome Intercom",
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            self._entry.runtime_data.addresses.async_add_listener(
                self.async_write_ha_state
            )
        )

    @property
    def available(self):
        coord = self._entry.runtime_data.addresses
        item = doors(coord.data).get(self.unique_id)
        return bool(coord.last_update_success and item and not item[1].get("blocked"))

    async def async_press(self):
        if self._entry is not None and not self.available:
            raise HomeAssistantError("Door unavailable")

        try:
            await self._api.open_door(self._domophone_id, self._door_id)
        except CityHomeAuthError as err:
            self._entry.async_start_reauth(self.hass)
            raise HomeAssistantError("CityHome requires reauthentication") from err
        except CityHomeError as err:
            raise HomeAssistantError(f"Door opening was not confirmed: {err}") from err


class Repair(StatusMixin, ButtonEntity):
    @property
    def available(self):
        return bool(
            self.relay.online
            and self.relay.mode == "fcm"
            and self.relay.desired
            and self.relay.token_ready
        )

    async def async_press(self):
        async with self.relay.lock:
            if not self.available:
                raise HomeAssistantError("No current FCM token")
            self.relay.next_attempt = 0
            status = await self.relay.reconcile(self.hass)
            self.relay.notify()
            if status:
                raise HomeAssistantError("CityHome registration failed")
