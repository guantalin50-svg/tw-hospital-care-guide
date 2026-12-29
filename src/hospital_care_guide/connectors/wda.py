"""勞動部／地方政府 data.gov.tw 私立就服機構評鑑開放資料載入器。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from hospital_care_guide.schemas.entities import WdaAgencyRecord

# 各縣市開放資料表頭命名不一，集中維護別名避免重複寫判斷。
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "license_no": ("許可證字號", "許可字號", "license_no"),
    "agency_name": ("機構名稱", "私立就業服務機構名稱", "仲介機構名稱", "agency_name", "name"),
    "tax_id": ("統一編號", "公司統一編號", "統編", "tax_id"),
    "county": ("縣市別", "縣市", "所屬縣市", "county"),
    "grade": ("評鑑等級", "等第", "評鑑等第", "grade"),
    "evaluation_year": ("評鑑年度", "年度", "evaluation_year"),
    "status": ("停復業狀態", "狀態", "現況", "status"),
}


def _pick_field(row: dict[str, Any], canonical: str) -> str | None:
    for alias in FIELD_ALIASES[canonical]:
        if alias in row and row[alias] is not None:
            val = str(row[alias]).strip()
            if val:
                return val
    return None


def _read_text_with_fallback(path: Path) -> str:
    raw = path.read_bytes()
    # 政府 CSV 仍常見 Big5/CP950 與帶 BOM 的 UTF-8，依序試探以避免亂碼。
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_wda_agencies(path: Path) -> list[WdaAgencyRecord]:
    """從本地 CSV 或 JSON 載入勞動部／地方政府就服機構名冊與評鑑資料。"""
    suffix = path.suffix.lower()
    rows: list[dict[str, Any]]

    if suffix == ".json":
        payload = json.loads(_read_text_with_fallback(path))
        if isinstance(payload, list):
            rows = [r for r in payload if isinstance(r, dict)]
        elif isinstance(payload, dict):
            nested = payload.get("records") or payload.get("data") or []
            rows = [r for r in nested if isinstance(r, dict)]
        else:
            rows = []
    elif suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        text = _read_text_with_fallback(path)
        reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
        rows = [dict(r) for r in reader]
    else:
        raise ValueError(f"不支援的 WDA 檔案格式: {path.suffix}")

    records: list[WdaAgencyRecord] = []
    for row in rows:
        name = _pick_field(row, "agency_name")
        if not name:
            continue
        records.append(
            WdaAgencyRecord(
                license_no=_pick_field(row, "license_no"),
                agency_name=name,
                tax_id=_pick_field(row, "tax_id"),
                county=_pick_field(row, "county"),
                grade=_pick_field(row, "grade"),
                evaluation_year=_pick_field(row, "evaluation_year"),
                status=_pick_field(row, "status"),
            )
        )
    return records
