"""測試 TWCompany 三種真實 API 回傳形狀解析。"""

from hospital_care_guide.connectors.twcompany import parse_twcompany_payload


def test_parse_company_shape() -> None:
    payload = {
        "data": {
            "公司名稱": "台灣積體電路製造股份有限公司",
            "資本總額(元)": "280,500,000,000",
            "實收資本額(元)": "259,323,649,700",
            "代表人姓名": "魏哲家",
            "公司所在地": "新竹科學園區新竹市力行六路8號",
            "登記現況": "核准設立",
            "核准設立日期": {"year": 1987, "month": 2, "day": 21},
            "所營事業資料": [["CC01080", "電子零組件製造業"], ["IG03010", "能源技術服務業"]],
            "董監事名單": [{"職稱": "董事長", "姓名": "魏哲家"}],
        }
    }
    rec = parse_twcompany_payload("22099131", payload)
    assert rec.entity_type == "company"
    assert rec.legal_name == "台灣積體電路製造股份有限公司"
    assert rec.representative == "魏哲家"
    assert rec.capital_ntd == 259323649700
    assert rec.established_date == "1987-02-21"
    assert rec.business_items == ["CC01080 電子零組件製造業", "IG03010 能源技術服務業"]
    assert rec.directors == ["魏哲家"]


def test_parse_business_shape() -> None:
    payload = {
        "data": {
            "商業名稱": "東岸照護企業社",
            "負責人姓名": "陳小華",
            "現況": "核准設立",
            "資本額(元)": "200,000",
            "地址": "花蓮縣花蓮市民政里範例七街12號1樓",
            "核准設立日期": {"year": 2018, "month": 1, "day": 24},
            "營業項目": "1\r\n\tE599010\r\n\t配管工程業\r\n2\r\n\tE801010\r\n\t室內裝潢業\r\n",
        }
    }
    rec = parse_twcompany_payload("55556666", payload)
    assert rec.entity_type == "business"
    assert rec.legal_name == "東岸照護企業社"
    assert rec.representative == "陳小華"
    assert rec.capital_ntd == 200000
    assert rec.established_date == "2018-01-24"
    assert rec.business_items == ["E599010 配管工程業", "E801010 室內裝潢業"]


def test_parse_cooperative_shape() -> None:
    payload = {
        "data": {
            "名稱": "有限責任台北市暹宸照顧服務勞動合作社",
            "資料來源": "http://register.good.nat.gov.tw/regcenter/csv/all.txt",
            "財政部": {},
        }
    }
    rec = parse_twcompany_payload("73904270", payload)
    assert rec.entity_type == "cooperative"
    assert rec.legal_name == "有限責任台北市暹宸照顧服務勞動合作社"
    assert rec.representative is None
    assert rec.address is None
