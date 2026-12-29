"""測試裁判書 Stage 1 預篩召回率、逐字引句驗證器與 F1 評測工具。"""

import json
from pathlib import Path

from hospital_care_guide.connectors.judicial import iter_judgments
from hospital_care_guide.pipelines.entity_resolution import resolve_entities
from hospital_care_guide.pipelines.judgment_triage import (
    evaluate_triage_predictions,
    prefilter_judgment,
    verify_judgment_triage_result,
)
from hospital_care_guide.schemas.entities import CompanyRecord, TenderAward
from hospital_care_guide.schemas.judgments import JudgmentTriageResult, VerbatimQuote

ENTITIES_FIXTURE = Path(__file__).resolve().parents[1] / "data/fixtures/sample_entities.json"
JUDGMENTS_FIXTURE = Path(__file__).resolve().parents[1] / "data/fixtures/sample_judgments.jsonl"


def _load_fixture():
    raw_ent = json.loads(ENTITIES_FIXTURE.read_text(encoding="utf-8"))
    clusters = resolve_entities(
        [TenderAward.model_validate(a) for a in raw_ent["awards"]],
        {k: CompanyRecord.model_validate(v) for k, v in raw_ent["companies"].items()},
    )
    docs = list(iter_judgments(JUDGMENTS_FIXTURE))
    gold = {}
    for line in JUDGMENTS_FIXTURE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            obj = json.loads(line)
            gold[obj["JID"]] = obj["gold"]
    return clusters, docs, gold


def test_prefilter_recall_and_noise_reduction() -> None:
    clusters, docs, gold = _load_fixture()
    results = {doc.jid: prefilter_judgment(doc, clusters) for doc in docs}

    # 所有真正的照護疏失／違約案必須 100% 進入 LLM，不得漏抓。
    positive_jids = [jid for jid, g in gold.items() if g["is_care_negligence_or_breach"]]
    assert len(positive_jids) == 5
    for jid in positive_jids:
        assert results[jid].routing == "send_to_llm", f"漏抓陽性案件 {jid}"

    # 純車禍求償案必須全部被擋在 Stage 1，節省 Token。
    traffic_jids = [jid for jid, g in gold.items() if g["dispute_category"] == "traffic_accident_fee_claim"]
    assert len(traffic_jids) == 5
    dropped_traffic = sum(1 for jid in traffic_jids if results[jid].routing == "drop_noise")
    assert dropped_traffic == 5


def test_verbatim_quote_grounding_catches_hallucination_and_contradiction() -> None:
    _, docs, _ = _load_fixture()
    fall_doc = next(d for d in docs if d.jid.endswith("606,20250312,1"))

    good = JudgmentTriageResult(
        jid=fall_doc.jid,
        vendor_cluster_id="ent_12345678",
        vendor_name_matched="安康照顧服務有限公司",
        is_company_defendant=True,
        company_role="defendant",
        is_care_negligence_or_breach=True,
        dispute_category="care_negligence_injury",
        summary="照服員未拉床欄導致跌倒。",
        evidence_quotes=[
            VerbatimQuote(quote="被告 安康照顧服務有限公司", purpose="party_role"),
            VerbatimQuote(quote="未依醫囑拉起床欄即離開病房，致病患自行下床跌倒", purpose="negligence_fact"),
        ],
        confidence=0.95,
    )
    verified_good = verify_judgment_triage_result(fall_doc, good)
    assert verified_good.quote_grounding_verified is True
    assert verified_good.grounding_errors == []

    bad = good.model_copy(
        update={
            "company_role": "plaintiff",  # 邏輯矛盾
            "dispute_category": "traffic_accident_fee_claim",  # 邏輯矛盾
            "evidence_quotes": [
                VerbatimQuote(quote="本院判賠一千萬元且原告全勝", purpose="outcome")  # 捏造引句
            ],
        }
    )
    verified_bad = verify_judgment_triage_result(fall_doc, bad)
    assert verified_bad.quote_grounding_verified is False
    assert len(verified_bad.grounding_errors) >= 3


def test_evaluate_triage_predictions_f1() -> None:
    _, docs, gold = _load_fixture()
    preds = []
    for doc in docs:
        g = gold[doc.jid]
        preds.append(
            JudgmentTriageResult(
                jid=doc.jid,
                is_company_defendant=g["is_company_defendant"],
                company_role=g["company_role"],
                is_care_negligence_or_breach=g["is_care_negligence_or_breach"],
                dispute_category=g["dispute_category"],
                summary="gold check",
                evidence_quotes=[VerbatimQuote(quote=doc.full_text[:10], purpose="party_role")],
                confidence=1.0,
                quote_grounding_verified=True,
            )
        )
    metrics = evaluate_triage_predictions(gold, preds)
    assert metrics["is_company_defendant"]["f1"] == 1.0
    assert metrics["is_care_negligence_or_breach"]["f1"] == 1.0
    assert metrics["quote_grounding_pass_rate"] == 1.0
