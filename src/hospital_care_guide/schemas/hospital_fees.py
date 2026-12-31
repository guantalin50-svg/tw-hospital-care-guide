"""Track A：醫院官網看護收費標準與反幻覺驗證結構。"""

from typing import Literal

from pydantic import BaseModel, Field


class HospitalTarget(BaseModel):
    hospital_id: str
    name: str
    level: Literal["醫學中心", "區域醫院", "地區醫院"]
    county: str
    official_domain: str
    search_keywords: list[str] = Field(default_factory=list)
    notes: str | None = None


class EvidenceAnchor(BaseModel):
    """保留原始來源雜湊與逐字引句，讓獨立驗證 Agent 與後續人工覆核都能回溯。"""

    source_url: str
    artifact_path: str | None = None
    artifact_sha256: str | None = None
    artifact_type: Literal["pdf", "image", "html"]
    page_number: int | None = None
    verbatim_quote: str


class CnySurchargeRule(BaseModel):
    rule_type: Literal["multiplier", "flat_add", "custom", "not_specified"] = (
        "not_specified"
    )
    multiplier: float | None = None
    flat_add_ntd: int | None = None
    days_description: str | None = None
    raw_text: str | None = None


class HospitalFeeExtraction(BaseModel):
    hospital_id: str
    hospital_name: str
    extracted_at: str
    extractor_model: str
    fee_12h_ntd: int | None = None
    fee_24h_ntd: int | None = None
    meal_fee_ntd: int | None = None
    meal_fee_policy: Literal["included", "separate", "unknown"] = "unknown"
    cny_surcharge: CnySurchargeRule = Field(default_factory=CnySurchargeRule)
    isolation_or_special_surcharge: str | None = None
    effective_date: str | None = None
    service_model: Literal["one_on_one", "shared_integrated", "both", "unknown"] = (
        "unknown"
    )
    notes: str | None = None
    evidence: list[EvidenceAnchor] = Field(default_factory=list)


class HallucinationIssue(BaseModel):
    field: str
    extracted_value: str | None = None
    observed_value: str | None = None
    severity: Literal["critical", "warning", "info"]
    reason: str


class FeeVerificationReport(BaseModel):
    hospital_id: str
    verdict: Literal["verified", "needs_correction", "unverifiable"]
    verifier_model: str
    verified_at: str
    issues: list[HallucinationIssue] = Field(default_factory=list)
    deterministic_warnings: list[str] = Field(default_factory=list)
    # 允許修正後的欄位值為數字、文字、布林或結構化規則 dict。
    corrected_fields: dict[str, object] = Field(default_factory=dict)
    summary: str
