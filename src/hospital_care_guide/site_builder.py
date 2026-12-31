"""將已處理且去識別化的資料輸出為靜態網站，並強制執行隱私洩漏檢查。"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hospital_care_guide.pipelines.fee_verifier import reconcile_fee_verification
from hospital_care_guide.schemas.hospital_fees import (
    FeeVerificationReport,
    HospitalFeeExtraction,
)

ASSETS_DIR = Path(__file__).resolve().parent / "site_assets"
SITE_MARKER_FILE = ".hcg-site-marker"
SITE_MARKER_CONTENT = "tw-hospital-care-guide-static-site\n"

# 採 fail-closed 規則阻斷個人帳號、本機路徑、程式碼倉庫與身分證字號誤入公開頁面。
FORBIDDEN_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("username_sunpochin", re.compile(r"sunpochin", re.IGNORECASE)),
    # 涵蓋 /Users/ 與 Windows 單／雙反斜線（JSON 跳脫後）使用者目錄路徑。
    ("local_home_path", re.compile(r"(?:/Users/|[A-Za-z]:\\{1,2}Users\\{1,2})")),
    ("github_url", re.compile(r"github\.com/", re.IGNORECASE)),
    ("gmail_address", re.compile(r"[A-Za-z0-9._%+-]+@gmail\.com", re.IGNORECASE)),
    # 改用 ASCII 英數邊界，確保緊鄰中文字（例如「證號A123456789止」）仍會被攔截。
    ("roc_national_id", re.compile(r"(?<![A-Za-z0-9])[A-Z][12]\d{8}(?![A-Za-z0-9])")),
)

TEXT_SUFFIXES = {".html", ".css", ".js", ".json", ".txt"}

VERDICT_SORT_ORDER = {
    "verified": 0,
    "needs_correction": 1,
    "unverifiable": 2,
    "pending": 3,
}


def _parse_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else 0


def _parse_track_b_report(
    report_path: Path,
    companies_path: Path | None = None,
) -> dict[str, Any]:
    """解析已去個資的 Markdown 報告，避免直接讀取含自然人 ID 的本地原始群組 JSON。"""
    result: dict[str, Any] = {
        "cluster_count": 0,
        "multi_entity_clusters": 0,
        "total_award_amount_ntd": 0,
        "enriched_registry_count": 0,
        "entity_types": {
            "company": 0,
            "business": 0,
            "cooperative": 0,
            "other": 0,
        },
        "wda_statuses": {
            "licensed_matched": 0,
            "unmatched_non_broker": 0,
            "unmatched_company": 0,
        },
        "top_vendors": [],
        "cross_track_highlights": [
            {
                "hospital_id": "vghtpe",
                "hospital_name": "臺北榮民總醫院",
                "source_label": "115.02.01 官方照服員申請辦法 PDF",
                "vendors": [
                    {
                        "pdf_name": "仁光照顧服務勞動社（中正樓）",
                        "tender_name": "有限責任臺北市仁光照顧服務勞動合作社",
                        "note": "同時出現於公開看護標案（4 標）",
                    },
                    {
                        "pdf_name": "萬洲通國際企業股份有限公司（思源樓等四棟）",
                        "tender_name": "萬洲通國際企業股份有限公司",
                        "note": "同時名列公開標案前 3 大得標廠商（18 標，NT$ 150,900,000）",
                    },
                ],
            }
        ],
        "manual_review_candidates": [
            {
                "group": "忻安企業社",
                "status": "未自動合併（待人工覆核）",
                "detail": "橫跨兩組統一編號（00626079、85493271），系統保守拒絕單憑同名合併衝突統編；實務需確認屬歇業重設或同名不同業主。",
            },
            {
                "group": "惟心有限公司 / 有限責任新北市惟心照護服務勞動合作社",
                "status": "保守未合併（待人工覆核）",
                "detail": "兩者皆剝出相同詞幹「惟心」，但合作社欠缺公開代表人資料且詞幹僅 2 字，系統拒絕自動合併以避免誤併。",
            },
            {
                "group": "日寶事業有限公司 / 社團法人日寶長期照護社會福利事業協會",
                "status": "跨組織型態並列（待人工覆核）",
                "detail": "相同品牌同時以營利公司（28105167）與社團法人協會（82538084）出現於看護相關標案。",
            },
        ],
    }

    if companies_path and companies_path.exists():
        raw_comp = json.loads(companies_path.read_text(encoding="utf-8"))
        result["enriched_registry_count"] = len(raw_comp) if isinstance(raw_comp, (dict, list)) else 0

    if not report_path.exists():
        return result

    lines = report_path.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if m := re.search(r"群組總數：\*\*(\d+)\*\*", line):
            result["cluster_count"] = int(m.group(1))
        elif m := re.search(r"多實體／別名合併群組：\*\*(\d+)\*\*", line):
            result["multi_entity_clusters"] = int(m.group(1))
        elif m := re.search(r"標案總金額合計：\*\*NT\$\s*([\d,]+)\*\*", line):
            result["total_award_amount_ntd"] = _parse_int(m.group(1))
        elif m := re.match(r"^\|\s*`(company|business|cooperative|other)`\s*\|\s*(\d+)\s*\|$", line):
            result["entity_types"][m.group(1)] = int(m.group(2))
        elif m := re.match(
            r"^\|\s*`(licensed_matched|unmatched_non_broker|unmatched_company)`\s*\|\s*(\d+)\s*\|",
            line,
        ):
            result["wda_statuses"][m.group(1)] = int(m.group(2))
        elif m := re.match(
            r"^\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*([\d,]+)\s*\|\s*`([^`]+)`\s*\|$",
            line,
        ):
            result["top_vendors"].append(
                {
                    "name": m.group(1).strip(),
                    "entity_type": m.group(2).strip(),
                    "tax_id": m.group(3).strip(),
                    "tender_count": int(m.group(4)),
                    "total_award_amount_ntd": _parse_int(m.group(5)),
                    "wda_status": m.group(6).strip(),
                }
            )

    return result


def _sanitize_evidence(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """移除本機 artifact_path，避免絕對路徑或使用者目錄外洩。"""
    sanitized: list[dict[str, Any]] = []
    for item in evidence:
        sanitized.append(
            {
                "source_url": item.get("source_url") or "",
                "artifact_type": item.get("artifact_type") or "html",
                "artifact_sha256": item.get("artifact_sha256"),
                "page_number": item.get("page_number"),
                "verbatim_quote": item.get("verbatim_quote") or "",
            }
        )
    return sanitized


def build_site_payload(
    targets_path: Path = Path("src/hospital_care_guide/workflows/hospital_targets.json"),
    fees_dir: Path = Path("data/processed/hospital_fees"),
    report_path: Path = Path("data/processed/entity_resolution_report.md"),
    companies_path: Path = Path("data/processed/companies.json"),
) -> dict[str, Any]:
    """組裝靜態網站所需的去識別化 JSON 資料。"""
    targets = json.loads(targets_path.read_text(encoding="utf-8"))
    fee_bundles: dict[str, dict[str, Any]] = {}

    if fees_dir.exists():
        for path in sorted(fees_dir.glob("*.json")):
            bundle = json.loads(path.read_text(encoding="utf-8"))
            hid = str(bundle.get("extraction", {}).get("hospital_id") or path.stem)
            fee_bundles[hid] = bundle

    hospitals: list[dict[str, Any]] = []
    for target in targets:
        hid = target["hospital_id"]
        bundle = fee_bundles.get(hid)
        if bundle:
            extraction = HospitalFeeExtraction.model_validate(bundle["extraction"])
            raw_verif = bundle.get("verification")
            if raw_verif:
                verif = reconcile_fee_verification(
                    extraction, FeeVerificationReport.model_validate(raw_verif)
                )
                verdict = verif.verdict
                verif_summary = verif.summary
                verif_issues = [i.model_dump() for i in verif.issues]
                det_warnings = verif.deterministic_warnings
                verified_at = verif.verified_at
            else:
                verdict = "unverifiable"
                verif_summary = "尚未完成獨立驗證。"
                verif_issues = []
                det_warnings = []
                verified_at = None

            ext_dict = extraction.model_dump()
            hospitals.append(
                {
                    "hospital_id": hid,
                    "name": target["name"],
                    "level": target["level"],
                    "county": target["county"],
                    "official_domain": target["official_domain"],
                    "status": "covered",
                    "verdict": verdict,
                    "service_model": ext_dict["service_model"],
                    "fee_12h_ntd": ext_dict["fee_12h_ntd"],
                    "fee_24h_ntd": ext_dict["fee_24h_ntd"],
                    "meal_fee_ntd": ext_dict["meal_fee_ntd"],
                    "meal_fee_policy": ext_dict["meal_fee_policy"],
                    "cny_surcharge": ext_dict["cny_surcharge"],
                    "isolation_or_special_surcharge": ext_dict["isolation_or_special_surcharge"],
                    "effective_date": ext_dict["effective_date"],
                    "notes": ext_dict["notes"],
                    "evidence": _sanitize_evidence(ext_dict["evidence"]),
                    "verification": {
                        "summary": verif_summary,
                        "verified_at": verified_at,
                        "issues": verif_issues,
                        "deterministic_warnings": det_warnings,
                    },
                }
            )
        else:
            hospitals.append(
                {
                    "hospital_id": hid,
                    "name": target["name"],
                    "level": target["level"],
                    "county": target["county"],
                    "official_domain": target["official_domain"],
                    "status": "pending",
                    "verdict": "pending",
                    "service_model": "pending",
                    "fee_12h_ntd": None,
                    "fee_24h_ntd": None,
                    "meal_fee_ntd": None,
                    "meal_fee_policy": "unknown",
                    "cny_surcharge": {
                        "rule_type": "not_specified",
                        "multiplier": None,
                        "flat_add_ntd": None,
                        "days_description": None,
                        "raw_text": None,
                    },
                    "isolation_or_special_surcharge": None,
                    "effective_date": None,
                    "notes": "尚待後續批次蒐集與獨立驗證官方公告。",
                    "evidence": [],
                    "verification": None,
                }
            )

    hospitals.sort(
        key=lambda h: (VERDICT_SORT_ORDER.get(h["verdict"], 9), h["county"], h["name"])
    )

    track_b = _parse_track_b_report(report_path, companies_path)
    cross_by_hospital: dict[str, list[dict[str, str]]] = {}
    for highlight in track_b.get("cross_track_highlights", []):
        h_id = highlight.get("hospital_id")
        if h_id:
            cross_by_hospital[h_id] = highlight.get("vendors", [])

    for hospital in hospitals:
        hospital["cross_track_vendors"] = cross_by_hospital.get(hospital["hospital_id"], [])

    covered = sum(1 for h in hospitals if h["status"] == "covered")
    verified = sum(1 for h in hospitals if h["verdict"] == "verified")

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "kpis": {
            "total_target_hospitals": len(hospitals),
            "covered_hospitals": covered,
            "verified_hospitals": verified,
            "track_b_clusters": track_b["cluster_count"],
            "track_b_total_award_ntd": track_b["total_award_amount_ntd"],
        },
        "hospitals": hospitals,
        "track_b": track_b,
    }


def assert_no_privacy_leaks(output_dir: Path) -> None:
    """掃描輸出目錄所有文字檔，只要命中禁詞或個資格式立即中止。"""
    for path in sorted(output_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "_headers":
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        for rule_name, pattern in FORBIDDEN_LEAK_PATTERNS:
            match = pattern.search(content)
            if match:
                rel = path.relative_to(output_dir)
                raise ValueError(
                    f"隱私檢查未通過：{rel} 命中規則 {rule_name}（片段：{match.group(0)}）"
                )


def _validate_output_dir(output_dir: Path, protected_paths: list[Path]) -> Path:
    """在清理或替換輸出目錄前嚴格把關，避免誤刪工作目錄、上層目錄或輸入資料。"""
    if output_dir.is_symlink():
        raise ValueError(f"拒絕使用符號連結作為靜態網站輸出目錄：{output_dir}")
    target = output_dir.resolve()
    cwd = Path.cwd().resolve()
    repo_root = Path(__file__).resolve().parents[2]

    if target == target.parent:
        raise ValueError(f"拒絕使用檔案系統根目錄作為輸出目錄：{target}")
    if target == cwd or cwd.is_relative_to(target):
        raise ValueError(f"拒絕使用工作目錄或其上層目錄作為輸出目錄：{target}")
    if target == repo_root or repo_root.is_relative_to(target):
        raise ValueError(f"拒絕使用專案根目錄或其上層目錄作為輸出目錄：{target}")

    for raw_inp in protected_paths:
        inp = raw_inp.resolve()
        if target == inp or target.is_relative_to(inp) or inp.is_relative_to(target):
            raise ValueError(f"輸出目錄不可與輸入路徑重疊：{target} vs {inp}")

    if target.exists():
        if not target.is_dir():
            raise ValueError(f"輸出路徑已存在且非目錄：{target}")
        is_empty = not any(target.iterdir())
        is_generated = (target / SITE_MARKER_FILE).is_file() or (
            (target / "data" / "site_data.json").is_file()
            and (target / "_headers").is_file()
            and (target / "index.html").is_file()
        )
        if not is_empty and not is_generated:
            raise ValueError(
                f"拒絕覆寫非空且未識別為靜態網站產物的目錄：{target}"
            )
    return target


def build_static_site(
    output_dir: Path = Path("site/dist"),
    targets_path: Path = Path("src/hospital_care_guide/workflows/hospital_targets.json"),
    fees_dir: Path = Path("data/processed/hospital_fees"),
    report_path: Path = Path("data/processed/entity_resolution_report.md"),
    companies_path: Path = Path("data/processed/companies.json"),
) -> dict[str, Any]:
    """於暫存目錄建置並完成 fail-closed 隱私掃描，通過後才原子切換至目標目錄。"""
    target = _validate_output_dir(
        output_dir,
        protected_paths=[targets_path, fees_dir, report_path, companies_path, ASSETS_DIR],
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=".site_stage_", dir=target.parent))
    backup_dir: Path | None = None

    try:
        for asset_name in ("index.html", "styles.css", "app.js", "_headers", "robots.txt"):
            shutil.copy2(ASSETS_DIR / asset_name, stage_dir / asset_name)

        payload = build_site_payload(
            targets_path=targets_path,
            fees_dir=fees_dir,
            report_path=report_path,
            companies_path=companies_path,
        )
        data_dir = stage_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "site_data.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # 寫入專屬產物標記檔，後續僅憑此標記或完整網站檔案組合判斷可安全覆寫，不再誤信 dist 目錄名稱。
        (stage_dir / SITE_MARKER_FILE).write_text(SITE_MARKER_CONTENT, encoding="utf-8")

        # 必須先通過隱私檢查才發布至目標目錄，確保未通過掃描的產物絕不會落地暴露。
        assert_no_privacy_leaks(stage_dir)

        if target.exists():
            backup_dir = target.parent / f".site_backup_{stage_dir.name.removeprefix('.site_stage_')}"
            target.rename(backup_dir)
        try:
            stage_dir.rename(target)
        except Exception:
            if backup_dir and backup_dir.exists() and not target.exists():
                backup_dir.rename(target)
            raise
        if backup_dir and backup_dir.exists():
            shutil.rmtree(backup_dir)
        return payload
    except Exception:
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        raise
