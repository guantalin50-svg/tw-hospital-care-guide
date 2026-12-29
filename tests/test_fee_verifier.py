"""測試 Track A 收費表確定性檢核與 verdict 強制升級邏輯。"""

import json
from pathlib import Path

from hospital_care_guide.pipelines.fee_verifier import (
    reconcile_fee_verification,
    run_deterministic_fee_checks,
)
from hospital_care_guide.schemas.hospital_fees import (
    FeeVerificationReport,
    HospitalFeeExtraction,
)

FIXTURE = Path(__file__).resolve().parents[1] / "data/fixtures/sample_fee_extractions.json"


def test_fee_verifier_fixture_cases() -> None:
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(cases) == 4

    for case in cases:
        extraction = HospitalFeeExtraction.model_validate(case["extraction"])
        report = FeeVerificationReport.model_validate(case["verifier_report"])

        det_warnings = run_deterministic_fee_checks(extraction)
        reconciled = reconcile_fee_verification(extraction, report)

        assert reconciled.verdict == case["expected_verdict"], f"case={case['case']}"
        for prefix in case["expected_warning_prefixes"]:
            assert any(w.startswith(prefix) for w in det_warnings), (
                f"case={case['case']} 缺少預期警告 {prefix}，實際={det_warnings}"
            )
