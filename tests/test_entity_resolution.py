"""測試實體正規化、Union-Find 分群 P/R=1.0 與 WDA 狀態分類。"""

import json
from pathlib import Path

from hospital_care_guide.pipelines.entity_resolution import (
    normalize_tw_address,
    normalize_tw_name,
    resolve_entities,
    strip_legal_shell,
)
from hospital_care_guide.schemas.entities import (
    CompanyRecord,
    TenderAward,
    WdaAgencyRecord,
)

FIXTURE = Path(__file__).resolve().parents[1] / "data/fixtures/sample_entities.json"


def test_name_and_shell_normalization() -> None:
    assert normalize_tw_name("臺灣臺北（安康）照顧") == "台灣台北安康照顧"
    stem, hint = strip_legal_shell("有限責任臺北市安康照顧服務勞動合作社")
    assert stem == "安康"
    assert hint == "cooperative"

    stem2, hint2 = strip_legal_shell("安康照顧服務有限公司")
    assert stem2 == "安康"
    assert hint2 == "company"


def test_address_building_key_ignores_neighborhood_and_floor() -> None:
    _, b1 = normalize_tw_address("花蓮縣花蓮市民政里範例七街12號1樓")
    _, b2 = normalize_tw_address("花蓮縣花蓮市範例七街12號3樓")
    assert b1 == b2 == "花蓮縣花蓮市範例七街12號"


def test_entity_resolution_fixture_exact_clusters_and_wda_status() -> None:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    awards = [TenderAward.model_validate(a) for a in raw["awards"]]
    companies = {k: CompanyRecord.model_validate(v) for k, v in raw["companies"].items()}
    wda_records = [WdaAgencyRecord.model_validate(w) for w in raw["wda_records"]]

    clusters = resolve_entities(awards, companies, wda_records)
    actual_groups = {frozenset(c.tax_ids) for c in clusters}
    expected_groups = {frozenset(g) for g in raw["expected_groups"]}
    assert actual_groups == expected_groups

    by_tax = {tid: c for c in clusters for tid in c.tax_ids}
    # 同統編兩案合計金額
    assert by_tax["12345678"].tender_count == 3
    assert by_tax["12345678"].total_award_amount_ntd == 3200000 + 4100000 + 2800000
    # 確認 WDA 分類正確
    assert by_tax["55556666"].wda_status == "unmatched_non_broker"
    assert by_tax["67890123"].wda_status == "licensed_matched"
    assert by_tax["78901234"].wda_status == "unmatched_company"
    # 永欣與永達同負責人且同棟不同樓層必須合併
    assert by_tax["34567890"].cluster_id == by_tax["45678901"].cluster_id
    assert any(e.method == "shared_rep_and_address" for e in by_tax["34567890"].edges)
    # 合作社與公司同負責人且詞幹相似必須合併，且不可誤併無關的南方照護
    assert by_tax["12345678"].cluster_id == by_tax["23456789"].cluster_id
    assert by_tax["12345678"].cluster_id != by_tax["78901234"].cluster_id


def test_fuzzy_name_same_county_does_not_merge_conflicting_tax_ids() -> None:
    awards = [
        TenderAward(
            job_number="T1",
            unit_id="H1",
            unit_name="測試醫院",
            title="住院看護",
            award_date=20260101,
            vendor_name="測試照護有限公司",
            vendor_tax_id="11111111",
            award_amount=100000,
        ),
        TenderAward(
            job_number="T2",
            unit_id="H2",
            unit_name="測試醫院",
            title="住院看護",
            award_date=20260102,
            vendor_name="測試照護有限公司",
            vendor_tax_id="22222222",
            award_amount=200000,
        ),
    ]
    companies = {
        "11111111": CompanyRecord(
            tax_id="11111111",
            legal_name="測試照護有限公司",
            entity_type="company",
            representative="測試甲",
            address="台北市中正區測試路1號",
        ),
        "22222222": CompanyRecord(
            tax_id="22222222",
            legal_name="測試照護有限公司",
            entity_type="company",
            representative="測試乙",
            address="台北市信義區範例路99號",
        ),
    }

    clusters = resolve_entities(awards, companies)
    tax_groups = [set(c.tax_ids) for c in clusters if c.tax_ids]
    assert {"11111111"} in tax_groups
    assert {"22222222"} in tax_groups
    assert len(tax_groups) == 2
