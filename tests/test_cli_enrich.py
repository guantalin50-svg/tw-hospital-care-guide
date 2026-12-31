"""測試 enrich-companies 在本地快取缺失時保留既有公開快照。"""

import json
from pathlib import Path

from typer.testing import CliRunner

from hospital_care_guide import cli
from hospital_care_guide.schemas.entities import CompanyRecord, TenderAward


def test_enrich_companies_preserves_existing_public_records_with_partial_limit(
    tmp_path: Path,
    monkeypatch,
) -> None:
    awards_path = tmp_path / "pcc_awards.json"
    local_path = tmp_path / "companies_local.json"
    public_path = tmp_path / "companies.json"

    awards = [
        TenderAward(
            job_number="J1",
            unit_id="H1",
            unit_name="測試醫院",
            title="住院看護",
            award_date=20260101,
            award_amount=500000,
            vendor_name="甲照護有限公司",
            vendor_tax_id="11111111",
        ),
        TenderAward(
            job_number="J2",
            unit_id="H2",
            unit_name="測試醫院",
            title="住院看護",
            award_date=20260102,
            award_amount=300000,
            vendor_name="乙照護有限公司",
            vendor_tax_id="22222222",
        ),
    ]
    awards_path.write_text(
        json.dumps([a.model_dump() for a in awards], ensure_ascii=False),
        encoding="utf-8",
    )

    # 預置已發布的兩筆公開基線（含待脫敏欄位驗證二次防禦）。
    baseline = {
        "11111111": CompanyRecord(
            tax_id="11111111",
            legal_name="甲照護有限公司",
            entity_type="company",
            representative="舊代表",
            directors=["舊董事"],
            address="舊地址",
        ).model_dump(),
        "22222222": CompanyRecord(
            tax_id="22222222",
            legal_name="乙照護有限公司",
            entity_type="company",
        ).model_dump(),
    }
    public_path.write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            self.calls: list[str] = []

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def show_by_tax_id(self, tax_id: str):
            self.calls.append(tax_id)
            return CompanyRecord(
                tax_id=tax_id,
                legal_name="甲照護新名稱有限公司",
                entity_type="company",
                representative="真實代表",
                directors=["真實董事"],
                address="台北市中正區範例路1號",
            )

    fake_client = FakeClient()
    monkeypatch.setattr(cli, "TwCompanyClient", lambda *a, **kw: fake_client)

    runner = CliRunner()
    res = runner.invoke(
        cli.app,
        [
            "enrich-companies",
            "--awards-file",
            str(awards_path),
            "--output",
            str(local_path),
            "--public-output",
            str(public_path),
            "--limit",
            "1",
        ],
    )
    assert res.exit_code == 0, res.output
    # 本地快取未讀入公開基線，因此仍須真的查詢最高金額統編 11111111。
    assert fake_client.calls == ["11111111"]
    local_data = json.loads(local_path.read_text(encoding="utf-8"))
    assert list(local_data.keys()) == ["11111111"]

    # 公開快照必須同時保留 11111111（新查詢結果）與 22222222（既有公開紀錄），且不含敏感欄位。
    public_data = json.loads(public_path.read_text(encoding="utf-8"))
    assert sorted(public_data.keys()) == ["11111111", "22222222"]
    assert public_data["11111111"]["legal_name"] == "甲照護新名稱有限公司"
    assert public_data["11111111"]["representative"] is None
    assert public_data["11111111"]["directors"] == []
    assert public_data["11111111"]["address"] is None


def test_enrich_companies_keeps_public_records_when_lookup_returns_none(
    tmp_path: Path,
    monkeypatch,
) -> None:
    awards_path = tmp_path / "pcc_awards.json"
    local_path = tmp_path / "companies_local.json"
    public_path = tmp_path / "companies.json"

    awards_path.write_text(
        json.dumps(
            [
                TenderAward(
                    job_number="J1",
                    unit_id="H1",
                    unit_name="測試醫院",
                    title="住院看護",
                    award_date=20260103,
                    award_amount=100000,
                    vendor_name="丙照護有限公司",
                    vendor_tax_id="33333333",
                ).model_dump()
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    public_path.write_text(
        json.dumps(
            {
                "33333333": CompanyRecord(
                    tax_id="33333333",
                    legal_name="丙照護有限公司",
                    entity_type="company",
                ).model_dump()
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    class NullClient:
        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def show_by_tax_id(self, tax_id: str):
            return None

    monkeypatch.setattr(cli, "TwCompanyClient", lambda *a, **kw: NullClient())

    runner = CliRunner()
    res = runner.invoke(
        cli.app,
        [
            "enrich-companies",
            "--awards-file",
            str(awards_path),
            "--output",
            str(local_path),
            "--public-output",
            str(public_path),
            "--limit",
            "5",
        ],
    )
    assert res.exit_code == 0, res.output
    public_data = json.loads(public_path.read_text(encoding="utf-8"))
    assert list(public_data.keys()) == ["33333333"]
