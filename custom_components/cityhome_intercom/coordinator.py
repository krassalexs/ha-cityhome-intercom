import logging
from datetime import timedelta

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt

from .const import DOMAIN
from .exceptions import CityHomeAuthError, CityHomeError

TYPES = {
    "1": "missed_call",
    "2": "answered_call",
    "3": "key",
    "4": "app",
    "5": "face",
    "6": "code",
    "7": "gate_call",
    "9": "vehicle",
    "10": "ble",
}


def make_coordinator(hass, entry, name, seconds, fetch):
    async def update():
        try:
            return await fetch()
        except CityHomeAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CityHomeError as err:
            raise UpdateFailed(str(err)) from err

    return DataUpdateCoordinator(
        hass,
        logging.getLogger(__name__),
        name=f"{DOMAIN} {name}",
        config_entry=entry,
        update_interval=timedelta(seconds=seconds),
        update_method=update,
    )


def doors(addresses):
    return {
        f"{a['houseId']}_{d['domophoneId']}_{d['doorId']}": (a["houseId"], d)
        for a in addresses or []
        for d in a.get("doors", [])
    }


class Journal:
    def __init__(self, api):
        self.api = api
        self.flats = None
        self.refresh_at = None
        self.seen = None
        self.day = None

    async def fetch(self):
        now = dt.now()
        day = now.date().isoformat()
        if self.refresh_at is None or now >= self.refresh_at:
            settings = await self.api.rows("address/getSettingsList")
            ids = {
                str(i["flatId"])
                for i in settings
                if i.get("flatId") and i.get("hasPlog") in ("t", True, "1")
            }
            if self.flats != ids:
                self.seen = None
            self.flats = ids
            self.refresh_at = now + timedelta(minutes=30)
        rows = {}
        for flat in sorted(self.flats):
            for item in await self.api.rows(
                "address/plog", {"flatId": flat, "day": day}
            ):
                kind = TYPES.get(str(item.get("event")))
                if (
                    not kind
                    or not item.get("uuid")
                    or not isinstance(item.get("date"), str)
                ):
                    continue
                uid = str(item["uuid"])
                rows[uid] = {
                    "type": kind,
                    "time": item["date"],
                    "preview": item.get("preview"),
                }
        ordered = sorted(rows, key=lambda uid: rows[uid]["time"])
        if day != self.day and self.seen is not None:
            self.seen = set()
        fresh = (
            []
            if self.seen is None
            else [rows[u] for u in ordered if u not in self.seen]
        )
        self.seen = (self.seen or set()) | set(rows)
        self.day = day
        return {
            "items": [rows[u] for u in ordered],
            "new": fresh,
            "enabled": bool(self.flats),
        }
