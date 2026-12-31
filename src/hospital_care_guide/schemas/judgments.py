"""Track B：司法院裁判書開放資料與兩階段撈針驗證結構。"""

from typing import Literal

from pydantic import BaseModel, Field


class JudgmentDocument(BaseModel):
    jid: str
    court: str | None = None
    year: int | None = None
    case_type: str | None = None
    case_no: str | None = None
    date: str | None = None
    title: str | None = None
    full_text: str


class PreFilterResult(BaseModel):
    jid: str
    matched_cluster_ids: list[str] = Field(default_factory=list)
    matched_names: list[str] = Field(default_factory=list)
    matched_in_party_header: bool = False
    car_accident_noise_score: int = 0
    care_dispute_signal_score: int = 0
    routing: Literal["drop_noise", "send_to_llm"]
    reasons: list[str] = Field(default_factory=list)


class VerbatimQuote(BaseModel):
    """要求模型附原文逐字引句，以便後續用確定性字串比對抓出幻覺。"""

    quote: str
    purpose: Literal["party_role", "negligence_fact", "outcome", "noise_evidence"]


class JudgmentTriageResult(BaseModel):
    jid: str
    vendor_cluster_id: str | None = None
    vendor_name_matched: str | None = None
    is_company_defendant: bool
    company_role: Literal[
        "defendant",
        "plaintiff",
        "third_party",
        "mentioned_only",
        "none",
    ]
    is_care_negligence_or_breach: bool
    dispute_category: Literal[
        "traffic_accident_fee_claim",
        "care_negligence_injury",
        "care_contract_breach",
        "labor_dispute",
        "other_unrelated",
    ]
    summary: str
    evidence_quotes: list[VerbatimQuote] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    input_truncated: bool = False
    needs_manual_review: bool = False
    quote_grounding_verified: bool = False
    grounding_errors: list[str] = Field(default_factory=list)
