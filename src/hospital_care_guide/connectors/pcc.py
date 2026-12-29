"""g0v / OpenFun 政府採購標案 API 連接器（含磁碟快取與得標廠商精準解析）。"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

from hospital_care_guide.schemas.entities import TenderAward

PCC_BASE_URL = "https://pcc-api.openfun.app"
TAX_ID_RE = re.compile(r"^\d{8}$")
BIDDER_INDEX_RE = re.compile(r"投標廠商:投標廠商(\d+):")


def _cache_path(cache_dir: Path, key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
    return cache_dir / f"{digest}.json"


def _parse_int_amount(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).replace(",", "").replace("元", "").strip()
    match = re.search(r"\d+", text)
    return int(match.group(0)) if match else None


def _is_valid_award_record(record: dict[str, Any]) -> bool:
    brief_type = str(record.get("brief", {}).get("type", ""))
    # 排除流標與廢標紀錄，避免把未決標案件混入廠商得標金額統計。
    return "決標" in brief_type and "無法決標" not in brief_type


def _extract_bidder_indices(keys: list[str]) -> set[str]:
    return {m.group(1) for k in keys if (m := BIDDER_INDEX_RE.search(k))}


def _extract_winners_from_detail(detail: dict[str, Any]) -> list[tuple[str, str | None]]:
    """從 /api/tender 明細精準抽出「是否得標 == 是」的投標廠商配對。"""
    winners: list[tuple[str, str | None]] = []
    bidder_indices: set[str] = set()
    for key in detail:
        if match := BIDDER_INDEX_RE.search(key):
            bidder_indices.add(match.group(1))

    for idx in sorted(bidder_indices, key=int):
        prefix = f"投標廠商:投標廠商{idx}:"
        is_winner = str(detail.get(f"{prefix}是否得標", "")).strip()
        if is_winner != "是":
            continue
        name = str(detail.get(f"{prefix}廠商名稱", "")).strip()
        raw_id = str(detail.get(f"{prefix}廠商代碼", "")).strip()
        tax_id = raw_id if TAX_ID_RE.match(raw_id) else None
        if name:
            winners.append((name, tax_id))
    return winners


def extract_winning_awards_from_record(
    record: dict[str, Any],
    detail_payload: dict[str, Any] | None = None,
) -> list[TenderAward]:
    """從單筆 PCC 搜尋結果抽出得標廠商；遇多重歧義時退回使用標案明細。"""
    if not _is_valid_award_record(record):
        return []

    brief = record.get("brief", {}) or {}
    companies = brief.get("companies", {}) or {}
    name_key: dict[str, list[str]] = companies.get("name_key") or {}
    id_key: dict[str, list[str]] = companies.get("id_key") or {}

    # brief.companies 同時混有落選與得標廠商，只篩鍵名明確含「得標廠商」者。
    winning_names = [
        name.strip()
        for name, keys in name_key.items()
        if name.strip() and any("得標廠商" in k for k in keys)
    ]

    valid_ids = [
        str(cid).strip()
        for cid in (companies.get("ids") or [])
        if TAX_ID_RE.match(str(cid).strip())
    ]

    # 以投標廠商N索引建立「索引 → 統編」對照，確保多得標商時不張冠李戴。
    index_to_tax_id: dict[str, str] = {}
    for cid, keys in id_key.items():
        cid_str = str(cid).strip()
        if not TAX_ID_RE.match(cid_str):
            continue
        for idx in _extract_bidder_indices(keys):
            index_to_tax_id[idx] = cid_str

    pairs: list[tuple[str, str | None]] = []
    ambiguous = False
    for name in winning_names:
        matched_indices = _extract_bidder_indices(name_key.get(name, []))
        matched_ids = {
            index_to_tax_id[idx] for idx in matched_indices if idx in index_to_tax_id
        }
        if len(matched_ids) == 1:
            pairs.append((name, next(iter(matched_ids))))
        elif len(winning_names) == 1 and len(valid_ids) == 1:
            pairs.append((name, valid_ids[0]))
        else:
            pairs.append((name, None))
            ambiguous = True

    if (not pairs or ambiguous) and detail_payload:
        detail_records = detail_payload.get("records") or []
        for detail_rec in reversed(detail_records):
            detail = detail_rec.get("detail") or {}
            if "決標" in str(detail.get("type", "")):
                detail_winners = _extract_winners_from_detail(detail)
                if detail_winners:
                    pairs = detail_winners
                    break

    if not pairs:
        return []

    job_number = str(record.get("job_number", "")).strip()
    unit_id = str(record.get("unit_id", "")).strip()
    unit_name = str(record.get("unit_name", "")).strip()
    title = str(brief.get("title", "")).strip()
    award_date = int(record.get("date") or 0)
    award_amount = _parse_int_amount(record.get("award_amount"))
    budget_amount = _parse_int_amount(record.get("budget_amount"))
    tender_api_url = record.get("tender_api_url")

    # 複數決標時無法從搜尋摘要拆出各家分得金額，避免重複灌水先設為 None 供明細覆核。
    per_vendor_amount = award_amount if len(pairs) == 1 else None

    return [
        TenderAward(
            job_number=job_number,
            unit_id=unit_id,
            unit_name=unit_name,
            title=title,
            award_date=award_date,
            award_amount=per_vendor_amount,
            budget_amount=budget_amount,
            vendor_name=vendor_name,
            vendor_tax_id=vendor_tax_id,
            tender_api_url=tender_api_url,
        )
        for vendor_name, vendor_tax_id in pairs
    ]


class PccClient:
    """帶磁碟快取與請求間隔的 OpenFun 標案 API 用戶端。"""

    def __init__(
        self,
        cache_dir: Path = Path("data/raw/pcc"),
        # pcc-api.openfun.app 在高頻連打多頁搜尋時會回傳 HTTP 429，預設拉長間隔為 1 秒。
        min_interval_sec: float = 1.0,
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

    def __enter__(self) -> PccClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cache_key = f"{url}|{json.dumps(params or {}, sort_keys=True, ensure_ascii=False)}"
        path = _cache_path(self.cache_dir, cache_key)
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

    def search_by_title(self, query: str, page: int = 1) -> dict[str, Any]:
        return self._get_json(
            f"{PCC_BASE_URL}/api/searchbytitle",
            params={"query": query, "page": page},
        )

    def fetch_tender_detail(self, unit_id: str, job_number: str) -> dict[str, Any]:
        return self._get_json(
            f"{PCC_BASE_URL}/api/tender",
            params={"unit_id": unit_id, "job_number": job_number},
        )

    def fetch_awards(
        self,
        queries: list[str],
        max_pages: int = 2,
        resolve_ambiguous_details: bool = True,
        max_detail_lookups: int = 25,
    ) -> list[TenderAward]:
        """跨多關鍵字抓決標公告並以 (unit_id, job_number, vendor_name) 去重。"""
        deduped: dict[tuple[str, str, str], TenderAward] = {}
        detail_lookups = 0

        for query in queries:
            q = query.strip()
            if not q:
                continue
            for page in range(1, max_pages + 1):
                payload = self.search_by_title(q, page=page)
                records = payload.get("records") or []
                if not records:
                    break

                for rec in records:
                    if not _is_valid_award_record(rec):
                        continue
                    awards = extract_winning_awards_from_record(rec)
                    needs_detail = any(a.vendor_tax_id is None for a in awards) or not awards
                    if (
                        resolve_ambiguous_details
                        and needs_detail
                        and detail_lookups < max_detail_lookups
                    ):
                        unit_id = str(rec.get("unit_id", "")).strip()
                        job_number = str(rec.get("job_number", "")).strip()
                        if unit_id and job_number:
                            try:
                                detail = self.fetch_tender_detail(unit_id, job_number)
                                awards = extract_winning_awards_from_record(rec, detail)
                                detail_lookups += 1
                            except httpx.HTTPError:
                                pass

                    for award in awards:
                        key = (award.unit_id, award.job_number, award.vendor_name)
                        if key not in deduped:
                            deduped[key] = award

                total_pages = int(payload.get("total_pages") or 1)
                if page >= total_pages:
                    break

        return sorted(
            deduped.values(),
            key=lambda a: (a.award_date, a.unit_id, a.job_number, a.vendor_name),
            reverse=True,
        )
