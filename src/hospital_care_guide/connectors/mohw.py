"""衛福部「住院整合照護服務」核定名單暖身匯入器（CSV / JSON / 多頁 PDF 文字抽取）。"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pypdf import PdfReader


class MohwIntegratedCareRecord(BaseModel):
    hospital_name: str
    level: str | None = None
    county: str | None = None
    approved_beds: int | None = None
    max_daily_copay_ntd: int | None = None
    contact_phone: str | None = None
    raw_line: str | None = None


def _parse_optional_int(value: Any) -> int | None:
    if value is None:
        return None
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


def _first_present(row: dict[str, Any], *keys: str) -> Any:
    """依優先序取第一個非 None 且非空白字串的值，保留數值 0 不被當成 falsy 略過。"""
    for key in keys:
        val = row.get(key)
        if val is not None and str(val).strip() != "":
            return val
    return None


def _extract_from_pdf(path: Path) -> list[MohwIntegratedCareRecord]:
    reader = PdfReader(str(path))
    records: list[MohwIntegratedCareRecord] = []
    # 衛福部 PDF 多為跨頁表格，採貪婪尾綴以保留「範例醫院新竹分院」等完整分院名稱。
    # 改用 \uff08/\uff09 避開 Ruff RUF001 歧義全形括號警告。
    hospital_re = re.compile(r"([\u4e00-\u9fffA-Za-z0-9()\uff08\uff09]+(?:醫院|醫學中心|分院))")
    level_suffix_re = re.compile(r"(醫院|分院)\s*(?:醫學中心|區域醫院|地區醫院)")
    for page in reader.pages:
        text = page.extract_text() or ""
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or "核定" in line and "床數" in line:
                continue
            level = next((lv for lv in ("醫學中心", "區域醫院", "地區醫院") if lv in line), None)
            # 先分離緊貼在醫院／分院後的層級字樣，避免把「範例醫院醫學中心」整個吞進院名。
            name_candidate_line = level_suffix_re.sub(r"\1", line)
            match = hospital_re.search(name_candidate_line)
            if not match:
                continue
            # 相容千分位逗號（如 1,500元）且避免從更長數字中段誤截。
            copay_match = re.search(r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d{3,4})(?!\d)\s*元", line)
            records.append(
                MohwIntegratedCareRecord(
                    hospital_name=match.group(1),
                    level=level,
                    max_daily_copay_ntd=(
                        int(copay_match.group(1).replace(",", "")) if copay_match else None
                    ),
                    raw_line=line,
                )
            )
    return records


def load_mohw_integrated_care(path: Path) -> list[MohwIntegratedCareRecord]:
    """載入衛福部住院整合照護服務核定名冊。"""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_from_pdf(path)

    raw_bytes = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    if suffix == ".json":
        payload = json.loads(text)
        rows = payload if isinstance(payload, list) else payload.get("records", [])
    elif suffix == ".csv":
        rows = list(csv.DictReader(text.splitlines()))
    else:
        raise ValueError(f"不支援的衛福部名冊格式: {path.suffix}")

    records: list[MohwIntegratedCareRecord] = []
    for row in rows:
        name = str(row.get("醫院名稱") or row.get("hospital_name") or "").strip()
        if not name:
            continue
        records.append(
            MohwIntegratedCareRecord(
                hospital_name=name,
                level=str(row.get("評鑑層級") or row.get("層級") or row.get("level") or "").strip() or None,
                county=str(row.get("縣市別") or row.get("縣市") or row.get("county") or "").strip() or None,
                approved_beds=_parse_optional_int(_first_present(row, "核定床數", "approved_beds")),
                max_daily_copay_ntd=_parse_optional_int(
                    _first_present(row, "每日最高自負額", "民眾自負額", "max_daily_copay_ntd")
                ),
                contact_phone=str(row.get("聯絡電話") or row.get("contact_phone") or "").strip() or None,
            )
        )
    return records
