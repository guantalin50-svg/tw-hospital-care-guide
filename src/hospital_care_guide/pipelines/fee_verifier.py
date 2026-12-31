"""Track A：醫院看護收費表確定性合理性檢核與驗證結果整併。"""

from __future__ import annotations

import re

from hospital_care_guide.schemas.hospital_fees import (
    FeeVerificationReport,
    HospitalFeeExtraction,
)

EFFECTIVE_DATE_RE = re.compile(
    r"^(?:1\d{2}[./\-年]\d{1,2}(?:[./\-月]\d{1,2}日?)?|20\d{2}[./\-]\d{1,2}(?:[./\-]\d{1,2})?)$"
)


def run_deterministic_fee_checks(extraction: HospitalFeeExtraction) -> list[str]:
    """用確定性區間與跨欄位規則攔截抄反、單位誤讀與缺證據問題。"""
    warnings: list[str] = []
    f12 = extraction.fee_12h_ntd
    f24 = extraction.fee_24h_ntd
    meal = extraction.meal_fee_ntd

    if f12 is not None and not (1000 <= f12 <= 3500):
        warnings.append(f"fee_12h_out_of_range: {f12}（預期 1,000–3,500 元）")
    if f24 is not None and not (1800 <= f24 <= 5500):
        warnings.append(f"fee_24h_out_of_range: {f24}（預期 1,800–5,500 元）")
    if meal is not None and not (0 <= meal <= 600):
        warnings.append(f"meal_fee_out_of_range: {meal}（預期 0–600 元）")

    if f12 is not None and f24 is not None:
        if f24 <= f12:
            warnings.append(
                f"swapped_or_invalid_12h_24h: fee_24h_ntd ({f24}) 必須大於 fee_12h_ntd ({f12})"
            )
        elif f12 > 0:
            ratio = f24 / f12
            if not (1.2 <= ratio <= 2.3):
                warnings.append(
                    f"ratio_12h_24h_unusual: 24h/12h 比值 {ratio:.2f}（預期 1.20–2.30）"
                )

    cny = extraction.cny_surcharge
    if cny.rule_type == "multiplier":
        if cny.multiplier is None or not (1.2 <= cny.multiplier <= 3.0):
            warnings.append(
                f"cny_multiplier_out_of_range: {cny.multiplier}（預期 1.2–3.0）"
            )
        if not (cny.raw_text and cny.raw_text.strip()):
            warnings.append("cny_rule_missing_raw_text: 春節倍率規則缺少原文引用")

    if extraction.effective_date:
        date_str = extraction.effective_date.strip()
        if not EFFECTIVE_DATE_RE.match(date_str):
            warnings.append(
                f"effective_date_unusual_format: {date_str}（預期民國如 113/01/01 或 ISO 2024-01-01）"
            )

    has_any_fee = any(v is not None for v in (f12, f24, meal))
    if not extraction.evidence:
        warnings.append("missing_provenance: 缺少 evidence 來源錨點")
    else:
        valid_anchor = any(
            bool(a.source_url.strip()) and bool(a.verbatim_quote.strip() or a.artifact_sha256)
            for a in extraction.evidence
        )
        if not valid_anchor:
            warnings.append("missing_provenance: evidence 缺少 source_url 或引句／雜湊")
    if has_any_fee and not extraction.evidence:
        warnings.append("ungrounded_fee_values: 有抽取價格但完全沒有證據錨點")

    return warnings


def reconcile_fee_verification(
    extraction: HospitalFeeExtraction,
    verifier_report: FeeVerificationReport,
) -> FeeVerificationReport:
    """整併獨立驗證 Agent 的意見與確定性檢查，只要出現嚴重異常就強制升級狀態。"""
    det_warnings = run_deterministic_fee_checks(extraction)
    merged_warnings = list(dict.fromkeys([*verifier_report.deterministic_warnings, *det_warnings]))

    has_critical_issue = any(issue.severity == "critical" for issue in verifier_report.issues)
    has_blocking_det = any(
        w.startswith(("swapped_or_invalid_12h_24h", "missing_provenance", "ungrounded_fee_values"))
        for w in det_warnings
    )
    has_any_fee = any(
        v is not None for v in (extraction.fee_12h_ntd, extraction.fee_24h_ntd, extraction.meal_fee_ntd)
    )

    # 無論是否有數值欄位，缺證據錨點皆不得維持 verified；但保留既有 unverifiable 供探索失敗紀錄。
    verdict = verifier_report.verdict
    if has_critical_issue or (has_blocking_det and (has_any_fee or verdict == "verified")):
        verdict = "needs_correction"

    return verifier_report.model_copy(
        update={
            "verdict": verdict,
            "deterministic_warnings": merged_warnings,
        }
    )
