from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from .exceptions import CityHomeResponseError


def checked(url):
    if not isinstance(url, str) or not url.lower().startswith(("https://", "http://")):
        raise CityHomeResponseError("Unsupported media URL")
    try:
        if urlsplit(url).hostname:
            return url
    except ValueError:
        pass
    raise CityHomeResponseError("Malformed media URL")


async def resolve(session, cam, preview=False):
    base = checked(cam["url"].strip())
    token = str(cam.get("token") or "").strip()
    kind = str(cam.get("serverType") or "flussonic").lower()
    if kind in ("macroscop", "forpost"):
        source = base + ("&" if "?" in base else "?") + token.lstrip("?&")
        if kind == "macroscop":
            return source
        parts = urlsplit(source)
        params = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() != "format"
        ]
        params.append(("Format", "JPG" if preview else "HLS"))
        try:
            async with session.post(
                urlunsplit(parts._replace(query="", fragment="")),
                data=params,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status == 200:
                    data = await r.json(content_type=None)
                    if isinstance(data, dict) and data.get("Error") in (
                        None,
                        False,
                        "",
                        0,
                        "0",
                    ):
                        return checked(data.get("URL"))
        except (aiohttp.ClientError, TimeoutError, ValueError):
            pass
        raise CityHomeResponseError("Forpost session failed")
    if kind == "nimble":
        path = "thumbnail.mp4" if preview else "playlist.m3u8"
        key = "wmsAuthSign"
    elif kind in ("sesameware", "flussonic"):
        path = (
            "index.m3u8"
            if str(cam.get("hlsMode")).lower() == "mpegts"
            else "index.fmp4.m3u8"
        )
        if preview:
            path = "preview.mp4"
        key = "token"
    else:
        raise CityHomeResponseError("Unsupported DVR")
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query[key] = token or query.get(key, "")
    return urlunsplit(
        parts._replace(
            path=parts.path.rstrip("/") + "/" + path,
            query=urlencode(query),
            fragment="",
        )
    )
