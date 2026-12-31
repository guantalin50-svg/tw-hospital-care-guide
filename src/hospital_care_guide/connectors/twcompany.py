"""OpenFun 台灣公司資料 API 連接器（相容公司、商業行號、合作社三種回傳形狀）。"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

from hospital_care_guide.schemas.entities import CompanyRecord, EntityType

TWCOMPANY_BASE_URL = "https://twcompany.openfun.app"


def _clean_str(value: Any) -> str | None:
    """將 JSON null 與純空白統一轉為 None，避免 str(None) 變成 'None' 誤觸實體合併。"""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_capital(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


def _parse_date_dict(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if not isinstance(value, dict):
        return None
    year, month, day = value.get("year"), value.get("month"), value.get("day")
    if year and month and day:
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    return None


def _parse_business_items_text(raw: str) -> list[str]:
    """解析商業登記營業項目常見的「序號 + 換行Tab + 代碼 + 名稱」純文字區塊。"""
    lines = [line.strip() for line in re.split(r"[\r\n]+", raw) if line.strip()]
    items: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].isdigit() and i + 2 < len(lines):
            code = lines[i + 1]
            desc = lines[i + 2]
            if re.match(r"^[A-Z][A-Z0-9]{4,8}$", code):
                items.append(f"{code} {desc}")
                i += 3
                continue
        items.append(lines[i])
        i += 1
    return items


def parse_twcompany_payload(tax_id: str, payload: dict[str, Any]) -> CompanyRecord:
    """將三種不同形狀的登記資料統一正規化為 CompanyRecord。"""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload

    # 形狀 1：公司登記（經濟部商工）
    if "公司名稱" in data:
        raw_items = data.get("所營事業資料") or []
        business_items = [
            f"{entry[0]} {entry[1]}".strip()
            for entry in raw_items
            if isinstance(entry, list) and len(entry) >= 2
        ]
        directors = [
            str(d.get("姓名", "")).strip()
            for d in (data.get("董監事名單") or [])
            if isinstance(d, dict) and str(d.get("姓名", "")).strip()
        ]
        capital = _parse_capital(data.get("實收資本額(元)"))
        if capital is None:
            capital = _parse_capital(data.get("資本總額(元)"))
        return CompanyRecord(
            tax_id=tax_id,
            legal_name=_clean_str(data.get("公司名稱")) or "",
            entity_type="company",
            status=_clean_str(data.get("登記現況")),
            representative=_clean_str(data.get("代表人姓名")),
            directors=directors,
            address=_clean_str(data.get("公司所在地")),
            capital_ntd=capital,
            established_date=_parse_date_dict(data.get("核准設立日期")),
            business_items=business_items,
            source_note="twcompany:company",
        )

    # 形狀 2：獨資／合夥商業登記（地方政府）
    if "商業名稱" in data:
        raw_biz = data.get("營業項目")
        if isinstance(raw_biz, str):
            business_items = _parse_business_items_text(raw_biz)
        elif isinstance(raw_biz, list):
            business_items = [str(item).strip() for item in raw_biz if str(item).strip()]
        else:
            business_items = []
        return CompanyRecord(
            tax_id=tax_id,
            legal_name=_clean_str(data.get("商業名稱")) or "",
            entity_type="business",
            status=_clean_str(data.get("現況")),
            representative=_clean_str(data.get("負責人姓名")),
            directors=[],
            address=_clean_str(data.get("地址")),
            capital_ntd=_parse_capital(data.get("資本額(元)")),
            established_date=_parse_date_dict(data.get("核准設立日期")),
            business_items=business_items,
            source_note="twcompany:business",
        )

    # 形狀 3：合作社或其他非公司法人（通常只有名稱與資料來源，缺乏負責人與地址）。
    name = str(data.get("名稱", "")).strip()
    source = str(data.get("資料來源", "")).strip()
    entity_type: EntityType = (
        "cooperative"
        if ("合作社" in name or "register.good.nat.gov.tw" in source)
        else "other"
    )
    return CompanyRecord(
        tax_id=tax_id,
        legal_name=name,
        entity_type=entity_type,
        status=None,
        representative=None,
        directors=[],
        address=None,
        capital_ntd=None,
        established_date=None,
        business_items=[],
        source_note=source or f"twcompany:{entity_type}",
    )


class TwCompanyClient:
    """帶磁碟快取與禮貌間隔的 OpenFun 台灣公司資料 API 用戶端。"""

    def __init__(
        self,
        cache_dir: Path = Path("data/raw/twcompany"),
        min_interval_sec: float = 0.25,
        timeout_sec: float = 20.0,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval_sec = min_interval_sec
        self._last_request_ts = 0.0
        self._client = httpx.Client(
            timeout=timeout_sec,
            headers={"User-Agent": "hospital-care-guide/0.1 (local research)"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TwCompanyClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_json(self, cache_key: str, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:20]
        path = self.cache_dir / f"{digest}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)

        resp = self._client.get(url, params=params)
        self._last_request_ts = time.monotonic()
        resp.raise_for_status()
        payload = resp.json()
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def show_by_tax_id(self, tax_id: str) -> CompanyRecord | None:
        clean_id = tax_id.strip()
        if not re.match(r"^\d{8}$", clean_id):
            return None
        try:
            payload = self._get_json(
                f"show:{clean_id}",
                f"{TWCOMPANY_BASE_URL}/api/show/{clean_id}",
            )
        except httpx.HTTPError:
            return None
        data = payload.get("data")
        if not isinstance(data, dict) or not data:
            return None
        record = parse_twcompany_payload(clean_id, payload)
        return record if record.legal_name else None

    def search_by_name(self, query: str) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        try:
            payload = self._get_json(
                f"search:{q}",
                f"{TWCOMPANY_BASE_URL}/api/search",
                params={"q": q},
            )
        except httpx.HTTPError:
            return []
        results = payload.get("data")
        return results if isinstance(results, list) else []
