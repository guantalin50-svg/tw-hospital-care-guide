"""測試衛福部住院整合照護 PDF 解析（院名層級分離、分院保留、千分位金額）。"""

from pathlib import Path

from hospital_care_guide.connectors import mohw


class _FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def extract_text(self) -> str:
        return self._text


class _FakeReader:
    def __init__(self, path: str) -> None:
        self.pages = [
            _FakePage(
                "\n".join(
                    [
                        "範例醫院醫學中心 1500元",
                        "範例醫院新竹分院 1,500元",
                    ]
                )
            )
        ]


def test_extract_from_pdf_separates_level_and_preserves_branch(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(mohw, "PdfReader", _FakeReader)
    pdf_path = tmp_path / "mohw.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    records = mohw.load_mohw_integrated_care(pdf_path)
    assert len(records) == 2
    assert records[0].hospital_name == "範例醫院"
    assert records[0].level == "醫學中心"
    assert records[0].max_daily_copay_ntd == 1500
    assert records[1].hospital_name == "範例醫院新竹分院"
    assert records[1].max_daily_copay_ntd == 1500
