import io
import json
import re
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from PIL import Image


THUMB_SIZE = 32


def _read(url, limit):
    request = Request(url, headers={"User-Agent": "KiCadPartsCollector"})
    with urlopen(request, timeout=5) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("응답 크기 초과")
    return data


def _thumbnail(url):
    if not isinstance(url, str) or not url:
        return None
    try:
        target = urlsplit(url)
        host = target.hostname or ""
        if target.scheme != "https" or not (
            host == "jlc-prod-smt.oss-eu-central-1.aliyuncs.com"
            or any(host == d or host.endswith("." + d) for d in ("lcsc.com", "jlcpcb.com"))
        ):
            return None
        with Image.open(io.BytesIO(_read(url, 5 * 1024 * 1024))) as image:
            if image.width * image.height > 16_000_000:
                return None
            image.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
            return image.convert("RGBA")
    except (ValueError, OSError, HTTPException, Image.DecompressionBombError):
        return None


def part_thumbnail(part):
    for field in ("minImageAccessIdUrl", "minImage", "componentImageUrl", "productBigImageAccessIdUrl"):
        photo = _thumbnail(part.get(field))
        if photo is not None:
            return photo
    code = part.get("componentCode")
    if not isinstance(code, str) or not re.fullmatch(r"C[0-9]+", code):
        return None
    try:
        payload = json.loads(_read("https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=" + code, 512 * 1024))
        info = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(info, dict) and info.get("productCode") == code:
            images = info.get("productImages")
            if isinstance(images, list) and images:
                return _thumbnail(images[0])
    except (ValueError, OSError, HTTPException):
        pass
    return None
