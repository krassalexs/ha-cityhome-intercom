from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt

from .coordinator import doors
from .relay import StatusMixin


def last_call(rows):
    return next(
        (
            row["time"]
            for row in reversed(rows)
            if row["type"] in ("answered_call", "missed_call")
        ),
        None,
    )


async def async_setup_entry(hass, entry, async_add_entities):
    d = entry.runtime_data
    sensors = [
        Value(
            entry, d.addresses, "doors_count", "Дверей", lambda data: len(doors(data))
        ),
        Value(entry, d.cameras, "cameras_count", "Камер", len),
        Value(
            entry,
            d.addresses,
            "last_update",
            "Обновление адресов",
            lambda data: dt.now().isoformat(timespec="seconds"),
        ),
    ]
    if d.relay:
        sensors.extend(
            BridgeTime(entry, key, title)
            for key, title in (
                ("last_seen", "Последняя связь с HA"),
                ("firebase_at", "Проверка Firebase"),
                ("last_push", "Последний push FCM"),
                ("last_registration", "Регистрация CityHome"),
            )
        )
    if d.unread:
        sensors.append(
            Value(
                entry,
                d.unread,
                "unread",
                "Непрочитанные сообщения",
                lambda count: count,
            )
        )
    if d.journal:
        for key, title, get in [
            (
                "last_event",
                "Последнее событие сегодня",
                lambda rows: rows[-1]["type"] if rows else None,
            ),
            ("last_call", "Последний вызов сегодня", last_call),
            (
                "missed_calls",
                "Пропущенные сегодня",
                lambda rows: sum(r["type"] == "missed_call" for r in rows),
            ),
        ]:
            sensors.append(
                Value(
                    entry,
                    d.journal,
                    key,
                    title,
                    lambda data, get=get: (
                        get(data["items"]) if data["enabled"] else None
                    ),
                )
            )
    async_add_entities(sensors)


class Value(CoordinatorEntity, SensorEntity):
    def __init__(self, entry, coord, key, title, get):
        super().__init__(coord)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = "CityHome " + title
        self.get = get
        self.read()

    def read(self):
        self._attr_native_value = (
            self.get(self.coordinator.data)
            if self.coordinator.last_update_success
            else None
        )

    def _handle_coordinator_update(self):
        self.read()
        super()._handle_coordinator_update()


class BridgeTime(StatusMixin, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        stamp = getattr(self.relay, self.key)
        return dt.utc_from_timestamp(stamp) if stamp else None
