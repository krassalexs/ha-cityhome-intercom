from homeassistant.components.camera import Camera, CameraEntityFeature, StreamType
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .exceptions import CityHomeError
from .media import resolve
from .preview import Preview


async def async_setup_entry(hass, config_entry, async_add_entities):
    coord = config_entry.runtime_data.cameras
    # Version 0.1.1 passed numeric IDs directly to the entity registry.
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, config_entry.entry_id):
        if entity.domain == "camera" and isinstance(entity.unique_id, int):
            uid = str(entity.unique_id)
            if not registry.async_get_entity_id("camera", DOMAIN, uid):
                registry.async_update_entity(entity.entity_id, new_unique_id=uid)

    added = set()

    def discover():
        entities = []
        for cam in coord.data or []:
            uid = str(cam["id"])
            if uid not in added:
                added.add(uid)
                entities.append(
                    IntercomCamera(
                        cam["id"], cam["name"], cam["url"], config_entry.runtime_data
                    )
                )
        if entities:
            async_add_entities(entities)

    config_entry.async_on_unload(coord.async_add_listener(discover))
    discover()


class IntercomCamera(Camera):
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_frontend_stream_type = StreamType.HLS
    _attr_motion_detection_enabled = False
    _attr_should_poll = False

    def __init__(self, camera_id, name: str, camera_url: str, runtime=None):
        super().__init__()
        self._attr_unique_id = str(camera_id)
        self._attr_name = f"Камера {name}"
        self.runtime = runtime
        self.cam = {"url": camera_url}
        self._refresh()
        self._attr_device_info = {
            "identifiers": {(DOMAIN, str(camera_id))},
            "name": name,
            "manufacturer": "Город Телеком",
            "model": "CityHome Intercom",
        }

    async def _rotate_stream(self):
        stream = self.stream
        cam = self.cam
        source = await self.stream_source()
        if (
            stream
            and stream is self.stream
            and cam is self.cam
            and source
            and stream.source != source
        ):
            stream.update_source(source)

    def _refresh(self):
        previous = self.cam
        if self.runtime:
            self.cam = next(
                (
                    c
                    for c in self.runtime.cameras.data or []
                    if str(c["id"]) == self.unique_id
                ),
                None,
            )
        self._preview = Preview(lambda: self.source(True))
        if self.hass:
            if (
                self.stream
                and self.available
                and (previous != self.cam or not self.stream.available)
            ):
                self.hass.async_create_task(self._rotate_stream())
            self.async_write_ha_state()

    @property
    def available(self):
        return bool(
            self.cam and (not self.runtime or self.runtime.cameras.last_update_success)
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.runtime.cameras.async_add_listener(self._refresh))

    async def source(self, preview):
        if not self.available:
            raise CityHomeError("Camera unavailable")
        return await resolve(
            self.runtime.api.session if self.runtime else None, self.cam, preview
        )

    async def async_camera_image(self, width=None, height=None):
        try:
            return await self._preview.image(width)
        except CityHomeError:
            return None

    async def stream_source(self):
        try:
            return await self.source(False)
        except CityHomeError:
            return None
