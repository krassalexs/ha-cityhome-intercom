import aiohttp

from .exceptions import (
    CityHomeAuthError,
    CityHomeConnectionError,
    CityHomeResponseError,
)


class FlatListUnavailable(CityHomeResponseError):
    pass


class IntercomAPI:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url="https://dawson.farm.cpx2.ru/mobile/",
    ):
        self.base_url = base_url
        self.session = session

        self.headers = {
            "Content-Type": "application/json",
            "user-agent": "SmartYard/1.0.0 (com.cityhome.smartyard.oem; build:3; iOS 18.5.0) Alamofire/5.10.1",
        }

    def set_token(self, token: str):
        if not isinstance(token, str) or not token.strip():
            raise CityHomeAuthError("Missing access token")
        self.headers["Authorization"] = f"Bearer {token}"

    async def _post(self, endpoint, payload=None) -> dict:
        if not endpoint.startswith("user/") and "Authorization" not in self.headers:
            raise CityHomeAuthError("Missing access token")
        try:
            async with self.session.post(
                self.base_url + endpoint,
                json=payload,
                headers=self.headers,
                timeout=aiohttp.ClientTimeout(total=15),
                allow_redirects=False,
            ) as response:
                status = response.status
                if status == 204 and endpoint in (
                    "address/getAddressList",
                    "address/getSettingsList",
                    "address/plog",
                    "cctv/all",
                ):
                    return {"data": []}
                if status == 204 and endpoint == "cctv/allTree":
                    return {"data": {"cameras": []}}
                if status == 204 and endpoint in (
                    "address/openDoor",
                    "user/ping",
                    "user/registerPushToken",
                ):
                    return {}
                if status == 401 or (status == 403 and endpoint.startswith("user/")):
                    raise CityHomeAuthError("Authentication failed")
                if status >= 500 or status in (408, 429):
                    raise CityHomeConnectionError(f"HTTP {status}")
                if status in (404, 405) and endpoint == "cctv/all":
                    raise FlatListUnavailable()
                if status != 200 or endpoint == "address/openDoor":
                    raise CityHomeResponseError(f"Unexpected HTTP {status}")
                result = await response.json()
        except (aiohttp.ContentTypeError, ValueError) as err:
            raise CityHomeResponseError("Invalid JSON") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CityHomeConnectionError("Request failed") from err

        if not isinstance(result, dict):
            raise CityHomeResponseError("Expected an object")
        if result.get("code") in (401, "401"):
            raise CityHomeAuthError("Authentication failed")
        if (
            result.get("errorText")
            or result.get("error")
            or result.get("code", 200) not in (200, "200")
        ):
            raise CityHomeResponseError("Request rejected")
        return result

    async def request_code(self, phone_number):
        result = await self._post("user/requestCode", {"userPhone": phone_number})
        if result.get("code") not in (200, "200"):
            raise CityHomeResponseError("SMS request not confirmed")

    async def confirm_code(self, phone_number, code, device_token) -> str:
        result = await self._post(
            "user/confirmCode",
            {"userPhone": phone_number, "smsCode": code, "deviceToken": device_token},
        )
        data = result.get("data")
        token = data.get("accessToken") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise CityHomeResponseError("Missing access token")
        return token

    async def get_address_list(self) -> list:
        data = (await self._post("address/getAddressList")).get("data")
        if not isinstance(data, list) or not all(
            isinstance(item, dict) for item in data
        ):
            raise CityHomeResponseError("Invalid addresses")
        for item in data:
            doors = item.get("doors", [])
            if (
                not isinstance(doors, list)
                or (doors and "houseId" not in item)
                or any(
                    not isinstance(d, dict)
                    or not {"domophoneId", "doorId", "name"} <= d.keys()
                    for d in doors
                )
            ):
                raise CityHomeResponseError("Invalid doors")
        return data

    async def unread(self):
        data = (await self._post("inbox/unreaded")).get("data")
        if not isinstance(data, dict) or not isinstance(data.get("count"), int):
            raise CityHomeResponseError("Invalid unread count")
        return data["count"]

    async def ping(self):
        await self._post("user/ping")
        return True

    async def rows(self, endpoint, payload=None):
        data = (await self._post(endpoint, payload)).get("data")
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
            raise CityHomeResponseError("Invalid list")
        return data

    async def get_cameras_list(self):
        try:
            cameras = await self.rows("cctv/all")
        except FlatListUnavailable:
            pending = [(await self._post("cctv/allTree")).get("data")]
            cameras = []
            while pending:
                node = pending.pop()
                if (
                    not isinstance(node, dict)
                    or not isinstance(node.get("childGroups", []), list)
                    or not isinstance(node.get("cameras", []), list)
                ):
                    raise CityHomeResponseError("Invalid camera group")
                cameras.extend(node.get("cameras", []))
                pending.extend(node.get("childGroups", []))
        unique = {}
        for c in cameras:
            if not isinstance(c, dict) or c.get("id") is None or "name" not in c:
                raise CityHomeResponseError("Invalid camera")
            if isinstance(c.get("url"), str) and c["url"].strip():
                unique.setdefault(str(c["id"]), c)
        return list(unique.values())

    async def open_door(self, domophone_id, door_id):
        await self._post(
            "address/openDoor", {"domophoneId": domophone_id, "doorId": door_id}
        )

    async def register_push(self, token):
        await self._post(
            "user/registerPushToken",
            {
                "platform": "android",
                "pushService": "fcm",
                "production": "t",
                "bundle": "io.citybridge.relay",
                "pushToken": token,
                "voipToken": "",
            },
        )
