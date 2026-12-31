"""測試 PCC 得標廠商精準解析（排除未得標商與流標紀錄）。"""

from hospital_care_guide.connectors.pcc import extract_winning_awards_from_record


def test_excludes_losing_bidder_and_pairs_winning_tax_id() -> None:
    record = {
        "date": 20261228,
        "job_number": "ETS11615",
        "unit_id": "A.21.100.4",
        "unit_name": "衛生福利部東區老人之家",
        "award_amount": 5225000,
        "budget_amount": 5500000,
        "brief": {
            "type": "決標公告",
            "title": "116年度公費院民重病住院看護勞務委外",
            "companies": {
                "ids": ["55556666", "99887766"],
                "names": ["東岸照護企業社", "陪跑有限公司"],
                "id_key": {
                    "55556666": ["投標廠商:投標廠商1:廠商代碼"],
                    "99887766": ["投標廠商:投標廠商2:廠商代碼"],
                },
                "name_key": {
                    "東岸照護企業社": [
                        "投標廠商:投標廠商1:廠商名稱",
                        "決標品項:第1品項:得標廠商1:得標廠商",
                    ],
                    "陪跑有限公司": ["投標廠商:投標廠商2:廠商名稱"],
                },
            },
        },
    }
    awards = extract_winning_awards_from_record(record)
    assert len(awards) == 1
    assert awards[0].vendor_name == "東岸照護企業社"
    assert awards[0].vendor_tax_id == "55556666"
    assert awards[0].award_amount == 5225000


def test_skips_failed_award_record() -> None:
    record = {
        "date": 20261220,
        "job_number": "FAIL001",
        "unit_id": "U1",
        "unit_name": "某醫院",
        "brief": {"type": "無法決標公告", "title": "看護標案", "companies": {}},
    }
    assert extract_winning_awards_from_record(record) == []


def test_falls_back_to_tender_detail_when_ambiguous() -> None:
    record = {
        "date": 20261228,
        "job_number": "MULTI01",
        "unit_id": "U2",
        "unit_name": "某醫院",
        "award_amount": 9000000,
        "brief": {
            "type": "決標公告",
            "title": "住院看護複數決標",
            "companies": {
                "ids": ["11111111", "22222222"],
                "names": ["甲廠商", "乙廠商"],
                "id_key": {},
                "name_key": {
                    "甲廠商": ["決標品項:第1品項:得標廠商1:得標廠商"],
                    "乙廠商": ["決標品項:第2品項:得標廠商1:得標廠商"],
                },
            },
        },
    }
    detail = {
        "records": [
            {
                "detail": {
                    "type": "決標公告",
                    "投標廠商:投標廠商1:廠商名稱": "甲廠商",
                    "投標廠商:投標廠商1:廠商代碼": "11111111",
                    "投標廠商:投標廠商1:是否得標": "是",
                    "投標廠商:投標廠商2:廠商名稱": "乙廠商",
                    "投標廠商:投標廠商2:廠商代碼": "22222222",
                    "投標廠商:投標廠商2:是否得標": "是",
                }
            }
        ]
    }
    awards = extract_winning_awards_from_record(record, detail)
    assert [(a.vendor_name, a.vendor_tax_id) for a in awards] == [
        ("甲廠商", "11111111"),
        ("乙廠商", "22222222"),
    ]
    # 複數決標避免重複計算總額
    assert all(a.award_amount is None for a in awards)
