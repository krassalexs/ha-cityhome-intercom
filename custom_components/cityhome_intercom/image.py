import re
from urllib.parse import urlsplit

import aiohttp
from homeassistant.components.image import ImageEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.runtime_data.journal:
        async_add_entities([LastImage(hass, entry)])


class LastImage(CoordinatorEntity, ImageEntity):
    _attr_name = "CityHome Последнее событие"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass, entry):
        ImageEntity.__init__(self, hass, verify_ssl=True)
        CoordinatorEntity.__init__(self, entry.runtime_data.journal)
        self.api = entry.runtime_data.api
        self._attr_unique_id = f"{entry.entry_id}_image"
        self.path = None
        self.refresh()

    def refresh(self):
        data = self.coordinator.data
        items = data["items"] if data else []
        url = items[-1]["preview"] if items else None
        match = (
            re.search(r"/address/plogCamshot/([a-zA-Z0-9_-]+)$", urlsplit(url).path)
            if isinstance(url, str)
            else None
        )
        path = "address/plogCamshot/" + match[1] if match else None
        if path != self.path:
            self.path = path
            self._attr_image_last_updated = dt.utcnow() if path else None

    @property
    def available(self):
        return self.coordinator.last_update_success and bool(self.path)

    def _handle_coordinator_update(self):
        self.refresh()
        super()._handle_coordinator_update()

    async def async_image(self):
        if not self.available:
            return None
        try:
            async with self.api.session.get(
                self.api.base_url + self.path,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status == 200 and r.content_type == "image/jpeg":
                    buf = bytearray()
                    async for chunk in r.content.iter_chunked(65536):
                        buf.extend(chunk)
                        if len(buf) > 8_000_000:
                            return None
                    return bytes(buf)
        except (aiohttp.ClientError, TimeoutError):
            return None
        return None
