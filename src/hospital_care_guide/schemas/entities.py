"""Track B：標案、商工／合作社登記、勞動部評鑑與實體對齊結構。"""

from typing import Literal

from pydantic import BaseModel, Field

EntityType = Literal["company", "business", "cooperative", "other"]


class TenderAward(BaseModel):
    job_number: str
    unit_id: str
    unit_name: str
    title: str
    award_date: int
    award_amount: int | None = None
    budget_amount: int | None = None
    vendor_name: str
    vendor_tax_id: str | None = None
    tender_api_url: str | None = None


class CompanyRecord(BaseModel):
    tax_id: str
    legal_name: str
    entity_type: EntityType
    status: str | None = None
    representative: str | None = None
    directors: list[str] = Field(default_factory=list)
    address: str | None = None
    capital_ntd: int | None = None
    established_date: str | None = None
    business_items: list[str] = Field(default_factory=list)
    source_note: str | None = None


class WdaAgencyRecord(BaseModel):
    license_no: str | None = None
    agency_name: str
    tax_id: str | None = None
    county: str | None = None
    grade: str | None = None
    evaluation_year: str | None = None
    status: str | None = None


class EntityMatchEdge(BaseModel):
    """記錄每次合併兩筆紀錄的理由與權重，避免黑盒分群無法稽核。"""

    left_key: str
    right_key: str
    method: Literal[
        "exact_tax_id",
        "normalized_name",
        "shared_rep_and_address",
        "shared_rep_brand",
        "fuzzy_name_same_county",
    ]
    score: float
    rationale: str


class CanonicalEntityCluster(BaseModel):
    cluster_id: str
    canonical_name: str
    brand_stem: str
    tax_ids: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    entity_types: list[EntityType] = Field(default_factory=list)
    representatives: list[str] = Field(default_factory=list)
    addresses: list[str] = Field(default_factory=list)
    tender_count: int = 0
    total_award_amount_ntd: int = 0
    # 區分「非外勞仲介所以不在名單」與「一般公司卻漏掉」，解讀評鑑涵蓋率才不會失真。
    wda_status: Literal[
        "licensed_matched",
        "unmatched_non_broker",
        "unmatched_company",
    ] = "unmatched_non_broker"
    wda_records: list[WdaAgencyRecord] = Field(default_factory=list)
    edges: list[EntityMatchEdge] = Field(default_factory=list)
