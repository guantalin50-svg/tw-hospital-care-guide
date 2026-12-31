"""司法院裁判書開放資料串流載入器（支援 .json / .jsonl / .zip）。"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from hospital_care_guide.schemas.judgments import JudgmentDocument


def _to_judgment(raw: dict[str, Any]) -> JudgmentDocument | None:
    """同時相容司法院官方大寫欄位（JID/JFULL）與自建小寫欄位（jid/full_text）。"""
    jid = str(raw.get("JID") or raw.get("jid") or "").strip()
    full_text = str(raw.get("JFULL") or raw.get("full_text") or "").strip()
    if not jid or not full_text:
        return None

    year_val = raw.get("JYEAR") if raw.get("JYEAR") is not None else raw.get("year")
    year_int: int | None = None
    if year_val is not None:
        try:
            year_int = int(str(year_val).strip())
        except ValueError:
            year_int = None

    court = raw.get("court") or (jid[:4] if len(jid) >= 4 else None)
    return JudgmentDocument(
        jid=jid,
        court=str(court).strip() if court else None,
        year=year_int,
        case_type=str(raw.get("JCASE") or raw.get("case_type") or "").strip() or None,
        case_no=str(raw.get("JNO") or raw.get("case_no") or "").strip() or None,
        date=str(raw.get("JDATE") or raw.get("date") or "").strip() or None,
        title=str(raw.get("JTITLE") or raw.get("title") or "").strip() or None,
        full_text=full_text,
    )


def iter_judgments(path: Path) -> Iterator[JudgmentDocument]:
    """逐筆串流讀取裁判書，避免將數 GB 開放資料壓縮包一次載入記憶體。"""
    suffix = path.suffix.lower()

    if suffix == ".zip":
        with zipfile.ZipFile(path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir() or not info.filename.lower().endswith(".json"):
                    continue
                with zf.open(info) as fp:
                    # 司法院 ZIP 內 JSON 成員偶含 UTF-8 BOM，使用 utf-8-sig 與單檔路徑一致。
                    raw = json.loads(fp.read().decode("utf-8-sig", errors="replace"))
                if isinstance(raw, dict):
                    if doc := _to_judgment(raw):
                        yield doc
                elif isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, dict) and (doc := _to_judgment(item)):
                            yield doc
        return

    if suffix == ".jsonl":
        with path.open("r", encoding="utf-8-sig") as fp:
            for line in fp:
                stripped = line.strip()
                if not stripped:
                    continue
                raw = json.loads(stripped)
                if isinstance(raw, dict) and (doc := _to_judgment(raw)):
                    yield doc
        return

    if suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(payload, dict):
            if doc := _to_judgment(payload):
                yield doc
        elif isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict) and (doc := _to_judgment(item)):
                    yield doc
        return

    raise ValueError(f"不支援的裁判書檔案格式: {path.suffix}")
