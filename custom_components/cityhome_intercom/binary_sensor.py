from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import doors
from .relay import StatusMixin


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [Connectivity(entry), Blocked(entry)]
    if entry.runtime_data.relay:
        entities.extend(
            BridgeStatus(entry, key, title)
            for key, title in (
                ("online", "Связь с HA"),
                ("firebase_ok", "Firebase Installations"),
                ("token_ready", "Токен FCM доступен"),
                ("registered", "Подписка CityHome"),
                ("listener", "Слушатель Android"),
            )
        )
    async_add_entities(entities)


class Connectivity(CoordinatorEntity, BinarySensorEntity):
    _attr_name = "CityHome API"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, entry):
        super().__init__(entry.runtime_data.health)
        self._attr_unique_id = f"{entry.entry_id}_api_connected"

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.last_update_success


class Blocked(CoordinatorEntity, BinarySensorEntity):
    _attr_name = "CityHome Ограничение доступа"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, entry):
        super().__init__(entry.runtime_data.addresses)
        self._attr_unique_id = f"{entry.entry_id}_blocked"

    @property
    def is_on(self):
        return any(d.get("blocked") for _, d in doors(self.coordinator.data).values())


class BridgeStatus(StatusMixin, BinarySensorEntity):
    @property
    def available(self):
        if self.key == "online":
            return True
        return self.relay.online and self.relay.mode == (
            "local" if self.key == "listener" else "fcm"
        )

    @property
    def is_on(self):
        return getattr(self.relay, self.key)
