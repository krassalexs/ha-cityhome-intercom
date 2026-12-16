from time import time

from homeassistant.components import persistent_notification
from homeassistant.components.event import EventEntity
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from .const import DOMAIN
from .coordinator import TYPES


def call_stamp(state, package, now):
    if not state or not package or state.state in ("unknown", "unavailable"):
        return None
    attrs = state.attributes
    if (
        attrs.get("package") != package
        or attrs.get("category") != "call"
        or attrs.get("channel_id") not in ("channel_calls_new", "channel_calls")
    ):
        return None
    try:
        posted = int(attrs.get("post_time"))
    except (TypeError, ValueError, OverflowError):
        return None
    return posted if -5000 <= now * 1000 - posted <= 30000 else None


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IntercomEvents(entry)])


class IntercomEvents(EventEntity):
    _attr_name = "CityHome Домофон"

    def __init__(self, entry):
        self._attr_event_types = [*TYPES.values(), "incoming_call"]
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}_events"
        self.last = 0

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        journal = self.entry.runtime_data.journal
        if journal:
            self.async_on_remove(journal.async_add_listener(self.log_changed))
        if self.entry.options.get("relay_key"):
            bridge = self.entry.runtime_data.relay
            fallback = bridge.emit
            bridge.emit = self.incoming
            self.async_on_remove(lambda: setattr(bridge, "emit", fallback))
            return
        source = self.entry.options.get("source")
        if source and self.entry.options.get("package"):
            self.last = int(time() * 1000)
            self.async_on_remove(
                async_track_state_change_event(self.hass, [source], self.notification)
            )

    @callback
    def notification(self, event):
        stamp = call_stamp(
            event.data.get("new_state"), self.entry.options["package"], time()
        )
        if not stamp or stamp <= self.last:
            return
        self.last = stamp
        self.incoming("android")

    def incoming(self, source):
        self.emit("incoming_call", {"source": source})
        persistent_notification.async_create(
            self.hass,
            "Входящий вызов с домофона",
            title="CityHome",
            notification_id=f"cityhome_call_{self.entry.entry_id}",
        )

    @callback
    def log_changed(self):
        journal = self.entry.runtime_data.journal
        if journal.last_update_success:
            for row in journal.data["new"]:
                self.emit(row["type"], {"source": "journal", "time": row["time"]})

    def emit(self, kind, attrs):
        self._trigger_event(kind, attrs)
        self.async_write_ha_state()
        self.hass.bus.async_fire(
            f"{DOMAIN}_event",
            {"entry_id": self.entry.entry_id, "event_type": kind, **attrs},
        )
