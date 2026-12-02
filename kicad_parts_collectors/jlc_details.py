from __future__ import annotations

import base64
import csv
import hmac
import json
import re
import secrets
import time
import urllib.request
from urllib.parse import urlsplit

from .collector import app_base_directory

DETAIL_PATH = "/overseas/openapi/component/getComponentDetailByCode"


def component_detail(code: str) -> dict:
    if not re.fullmatch(r"C[0-9]+", code):
        raise ValueError("올바른 LCSC 번호가 아닙니다.")
    assets = app_base_directory() / "assets"
    keys = assets / "jlc_api_key"
    app_file = keys / "app_id.txt"
    try:
        app = (app_file if app_file.is_file() else assets / "app_id.txt").read_text(encoding="utf-8-sig").strip()
        with (keys / "SecretKey.csv").open(encoding="utf-8-sig", newline="") as stream:
            fields = {k.strip().lower(): v.strip() for k, v in csv.reader(stream) if k.strip()}
        access, secret = fields["accesskey"], fields["secretkey"]
        if not all((app, access, secret)):
            raise ValueError
    except (OSError, ValueError, KeyError, csv.Error):
        raise ValueError("JLCPCB App ID 또는 키 CSV를 확인하세요.") from None
    body = json.dumps({"componentCodes": [code]}, separators=(",", ":"))
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    signed = f"POST\n{DETAIL_PATH}\n{stamp}\n{nonce}\n{body}\n"
    signature = base64.b64encode(hmac.digest(secret.encode(), signed.encode(), "sha256")).decode()
    auth = f'JOP appid="{app}",accesskey="{access}",timestamp="{stamp}",nonce="{nonce}",signature="{signature}"'
    req = urllib.request.Request("https://open.jlcpcb.com" + DETAIL_PATH, body.encode(),
                                 headers={"Content-Type": "application/json"})
    # 다른 호스트로 리디렉션될 때 인증 헤더를 전달하지 않는다.
    req.add_unredirected_header("Authorization", auth)
    with urllib.request.urlopen(req, timeout=15) as response:
        result = json.load(response)
    if result.get("success") is not True or result.get("code") != 200:
        raise ValueError("JLCPCB 상세 조회가 거절되었습니다. API 권한을 확인하세요.")
    for item in result.get("data") or []:
        if item.get("componentCode") == code:
            return item
    raise ValueError(f"{code}의 상세 정보가 없습니다.")


def detail_specs(part):
    fields = (("LCSC", "componentCode"), ("제조사 부품번호", "componentModel"),
              ("제조사", "componentBrandEn"), ("패키지", "componentSpecification"),
              ("JLCPCB 재고", "stockCount"), ("설명", "description"))
    rows = [(label, str(part[k])) for label, k in fields if part.get(k) not in (None, "")]
    rows.extend((str(p["parameterName"]), str(p["parameterValue"])) for p in part.get("parameters") or []
                if p.get("parameterName") and p.get("parameterValue") not in (None, ""))
    return rows


def datasheet_url(part):
    for key in ("datasheetUrl", "dataManualOfficialLink", "dataManualUrl"):
        url = part.get(key)
        if isinstance(url, str) and urlsplit(url).scheme == "https" and urlsplit(url).hostname:
            return url
    return ""
