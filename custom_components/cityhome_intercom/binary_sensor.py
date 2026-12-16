from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import doors


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Connectivity(entry), Blocked(entry)])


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
