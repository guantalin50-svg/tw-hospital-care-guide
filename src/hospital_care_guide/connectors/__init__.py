"""五大資料來源與商工登記開放資料連接器。"""

from hospital_care_guide.connectors.judicial import iter_judgments
from hospital_care_guide.connectors.mohw import load_mohw_integrated_care
from hospital_care_guide.connectors.pcc import (
    PccClient,
    extract_winning_awards_from_record,
)
from hospital_care_guide.connectors.twcompany import (
    TwCompanyClient,
    parse_twcompany_payload,
)
from hospital_care_guide.connectors.wda import load_wda_agencies

__all__ = [
    "PccClient",
    "TwCompanyClient",
    "extract_winning_awards_from_record",
    "iter_judgments",
    "load_mohw_integrated_care",
    "load_wda_agencies",
    "parse_twcompany_payload",
]
