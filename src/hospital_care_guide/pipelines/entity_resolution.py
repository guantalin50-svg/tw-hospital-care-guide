"""跨資料集台灣照護廠商實體對齊（Union-Find + 可解釋邊證據）。"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from hospital_care_guide.schemas.entities import (
    CanonicalEntityCluster,
    CompanyRecord,
    EntityMatchEdge,
    EntityType,
    TenderAward,
    WdaAgencyRecord,
)

TW_COUNTIES = (
    "台北市",
    "新北市",
    "桃園市",
    "台中市",
    "台南市",
    "高雄市",
    "基隆市",
    "新竹市",
    "嘉義市",
    "新竹縣",
    "苗栗縣",
    "彰化縣",
    "南投縣",
    "雲林縣",
    "嘉義縣",
    "屏東縣",
    "宜蘭縣",
    "花蓮縣",
    "台東縣",
    "澎湖縣",
    "金門縣",
    "連江縣",
)

COUNTY_PATTERN = "|".join(re.escape(c) for c in TW_COUNTIES)
PUNCT_RE = re.compile(r"[\s\-_.,，。、・·/\\()（）\[\]【】「」『』:：;；'\"`]+")
# 限定於區／市／鄉／鎮之後才剝除里村鄰，避免吃掉「花蓮市」或含「里」字的路名。
NEIGHBORHOOD_RE = re.compile(
    r"(?<=[區市鄉鎮])[\u4e00-\u9fff]{1,3}(?:里|村)(?!路|街|段)(?:\d+鄰)?|(?<=[區市鄉鎮里村])\d+鄰"
)
# 樓層清除須同時涵蓋阿拉伯數字與中文數字（如「三樓」），避免同棟不同層產生不同鍵值。
FLOOR_RE = re.compile(
    r"(?:地下[一二三四五六七八九十百\d]+(?:樓|層|F)|(?:B\d+|[一二三四五六七八九十百廿卅\d]+)[樓層F](?:之\d+)?(?:[-、之][一二三四五六七八九十百廿卅\d]+[樓層F]?)?).*$"
)

# 與 site_builder 一致採 ASCII 邊界，避免緊鄰中文字的身分證字號漏網。
ROC_NATIONAL_ID_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z][12]\d{8}(?![A-Za-z0-9])")


def _redact_personal_ids(text: str) -> str:
    return ROC_NATIONAL_ID_RE.sub("[REDACTED_ID]", text)

COOP_PREFIX_RE = re.compile(rf"^(?:有限責任|保證責任)(?:{COUNTY_PATTERN})?")
COUNTY_PREFIX_RE = re.compile(rf"^(?:{COUNTY_PATTERN})")

SHELL_SUFFIXES: tuple[tuple[str, EntityType], ...] = (
    ("照顧服務勞動合作社", "cooperative"),
    ("照護服務勞動合作社", "cooperative"),
    ("居家服務勞動合作社", "cooperative"),
    ("勞動合作社", "cooperative"),
    # 長詞綴優先，讓同品牌跨「有限公司」與「照顧服務勞動合作社」剝出對稱詞幹。
    ("照顧服務股份有限公司", "company"),
    ("照護服務股份有限公司", "company"),
    ("居家服務股份有限公司", "company"),
    ("照顧服務有限公司", "company"),
    ("照護服務有限公司", "company"),
    ("居家服務有限公司", "company"),
    ("股份有限公司", "company"),
    ("企業有限公司", "company"),
    ("有限公司", "company"),
    ("照顧服務社", "business"),
    ("人力仲介", "company"),
    ("企業社", "business"),
    ("工程行", "business"),
    ("實業社", "business"),
    ("商行", "business"),
    ("行號", "business"),
)


def normalize_tw_name(name: str) -> str:
    """NFKC 半形化、去標點空白並統一「臺→台」，避免異體字造成假性失配。"""
    text = unicodedata.normalize("NFKC", name or "")
    text = text.replace("臺灣", "台灣").replace("臺", "台")
    return PUNCT_RE.sub("", text).strip()


def strip_legal_shell(name: str) -> tuple[str, EntityType | None]:
    """剝除法律組織殼層與縣市前綴以取得核心品牌詞幹，並防呆避免過度剝除。"""
    norm = normalize_tw_name(name)
    hint: EntityType | None = None
    stem = norm

    coop_match = COOP_PREFIX_RE.match(stem)
    if coop_match:
        hint = "cooperative"
        candidate = stem[coop_match.end() :]
        if len(candidate) >= 2:
            stem = candidate

    for suffix, suffix_type in SHELL_SUFFIXES:
        if stem.endswith(suffix):
            candidate = stem[: -len(suffix)]
            if hint is None:
                hint = suffix_type
            # 若剝除後剩不到 2 個字，代表原名本身極短，保留較長結果避免誤併。
            if len(candidate) >= 2:
                stem = candidate
            break

    county_match = COUNTY_PREFIX_RE.match(stem)
    if county_match:
        candidate = stem[county_match.end() :]
        if len(candidate) >= 2:
            stem = candidate

    return stem, hint


def extract_county(address: str | None) -> str | None:
    if not address:
        return None
    norm = unicodedata.normalize("NFKC", address).replace("臺", "台")
    for county in TW_COUNTIES:
        if county in norm:
            return county
    return None


def normalize_tw_address(addr: str | None) -> tuple[str, str]:
    """回傳 (完整正規化地址, 去除里鄰與樓層後的建築物鍵)，方便抓同棟不同樓層關聯公司。"""
    if not addr:
        return "", ""
    norm = unicodedata.normalize("NFKC", addr).replace("臺灣", "台灣").replace("臺", "台")
    norm = re.sub(r"\s+", "", norm)
    # 去掉開頭五碼/三碼郵遞區號，防止同一地址因有無郵遞區號而對不上。
    norm = re.sub(r"^\d{3,6}", "", norm)
    without_neighborhood = NEIGHBORHOOD_RE.sub("", norm)
    building = FLOOR_RE.sub("", without_neighborhood)
    return norm, building


class _UnionFind:
    def __init__(self, keys: list[str]) -> None:
        self.parent = {k: k for k in keys}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if ra < rb:
            self.parent[rb] = ra
        else:
            self.parent[ra] = rb
        return True


@dataclass
class _EntityNode:
    key: str
    display_name: str
    norm_name: str
    brand_stem: str
    tax_ids: set[str] = field(default_factory=set)
    aliases: set[str] = field(default_factory=set)
    entity_types: set[EntityType] = field(default_factory=set)
    representatives: set[str] = field(default_factory=set)
    addresses: set[str] = field(default_factory=set)
    building_keys: set[str] = field(default_factory=set)
    counties: set[str] = field(default_factory=set)
    tender_count: int = 0
    total_award_amount_ntd: int = 0


def _infer_type_from_name(name: str, hint: EntityType | None) -> EntityType:
    if hint:
        return hint
    norm = normalize_tw_name(name)
    if "合作社" in norm:
        return "cooperative"
    if "股份有限公司" in norm or "有限公司" in norm:
        return "company"
    if any(tok in norm for tok in ("企業社", "商行", "工程行", "實業社", "照顧服務社")):
        return "business"
    return "other"


def resolve_entities(
    awards: list[TenderAward],
    companies: dict[str, CompanyRecord] | list[CompanyRecord],
    wda_records: list[WdaAgencyRecord] | None = None,
) -> list[CanonicalEntityCluster]:
    """整合標案得標商、商工／合作社登記與勞動部評鑑名冊，產出可解釋分群。"""
    company_map: dict[str, CompanyRecord] = (
        {c.tax_id: c for c in companies} if isinstance(companies, list) else dict(companies)
    )
    wda_list = wda_records or []
    nodes: dict[str, _EntityNode] = {}

    def get_or_create(key: str, raw_name: str, tax_id: str | None = None) -> _EntityNode:
        norm = normalize_tw_name(raw_name)
        stem, hint = strip_legal_shell(raw_name)
        if key not in nodes:
            nodes[key] = _EntityNode(
                key=key,
                display_name=raw_name.strip(),
                norm_name=norm,
                brand_stem=stem,
            )
        node = nodes[key]
        if raw_name.strip():
            node.aliases.add(raw_name.strip())
        if tax_id:
            node.tax_ids.add(tax_id)
        if not node.entity_types and raw_name.strip():
            node.entity_types.add(_infer_type_from_name(raw_name, hint))
        return node

    def apply_company(node: _EntityNode, comp: CompanyRecord) -> None:
        node.tax_ids.add(comp.tax_id)
        if comp.legal_name:
            node.display_name = comp.legal_name
            node.norm_name = normalize_tw_name(comp.legal_name)
            stem, _ = strip_legal_shell(comp.legal_name)
            node.brand_stem = stem
            node.aliases.add(comp.legal_name)
        node.entity_types.add(comp.entity_type)
        if comp.representative:
            node.representatives.add(normalize_tw_name(comp.representative))
        if comp.address:
            full_norm, building = normalize_tw_address(comp.address)
            if full_norm:
                node.addresses.add(comp.address.strip())
            if building:
                node.building_keys.add(building)
            if county := extract_county(comp.address):
                node.counties.add(county)

    for tax_id, comp in company_map.items():
        node = get_or_create(tax_id, comp.legal_name, tax_id)
        node.entity_types.clear()
        apply_company(node, comp)

    for award in awards:
        key = award.vendor_tax_id if award.vendor_tax_id else f"name:{normalize_tw_name(award.vendor_name)}"
        node = get_or_create(key, award.vendor_name, award.vendor_tax_id)
        if award.vendor_tax_id and award.vendor_tax_id in company_map:
            apply_company(node, company_map[award.vendor_tax_id])
        node.tender_count += 1
        if award.award_amount:
            node.total_award_amount_ntd += award.award_amount

    # 排序確保每次執行分群 ID 與主代表名稱具備確定性。
    keys = sorted(nodes.keys())
    uf = _UnionFind(keys)
    # 追蹤每個 Union-Find 連通分量累積的統編集合，防止缺統編節點橋接兩個不同統編。
    component_tax_ids: dict[str, set[str]] = {k: set(nodes[k].tax_ids) for k in keys}
    edges: list[EntityMatchEdge] = []

    def try_link(
        a: str,
        b: str,
        method: EntityMatchEdge.__annotations__["method"],
        score: float,
        rationale: str,
        *,
        forbid_tax_conflict: bool = False,
    ) -> bool:
        ra = uf.find(a)
        rb = uf.find(b)
        if ra == rb:
            return False
        ta = component_tax_ids[ra]
        tb = component_tax_ids[rb]
        if forbid_tax_conflict and ta and tb and ta != tb:
            return False
        if uf.union(ra, rb):
            new_root = uf.find(ra)
            merged_tax = ta | tb
            component_tax_ids[new_root] = merged_tax
            edges.append(
                EntityMatchEdge(
                    left_key=a,
                    right_key=b,
                    method=method,
                    score=round(score, 4),
                    rationale=rationale,
                )
            )
            return True
        return False

    # 1. 同統編
    tax_index: dict[str, list[str]] = defaultdict(list)
    for k in keys:
        for tid in nodes[k].tax_ids:
            tax_index[tid].append(k)
    for tid, group in tax_index.items():
        for other in group[1:]:
            try_link(group[0], other, "exact_tax_id", 1.0, f"相同統一編號 {tid}")

    # 2. 正規化名稱／別名完全相同（僅合併缺統編節點與唯一對應目標，禁止單憑同名硬併衝突統編）
    name_index: dict[str, list[str]] = defaultdict(list)
    for k in keys:
        indexed_names = {
            norm
            for raw in (nodes[k].norm_name, *nodes[k].aliases)
            if (norm := normalize_tw_name(raw))
        }
        for norm in sorted(indexed_names):
            name_index[norm].append(k)

    for norm_name, group in sorted(name_index.items()):
        tax_roots: dict[str, str] = {}
        taxless_keys: list[str] = []
        for k in group:
            root = uf.find(k)
            if component_tax_ids[root]:
                tax_roots.setdefault(root, k)
            else:
                taxless_keys.append(k)
        # 缺統編的同名節點彼此先合併，避免重複零散標案分裂。
        for other in taxless_keys[1:]:
            try_link(
                taxless_keys[0],
                other,
                "normalized_name",
                0.95,
                f"正規化名稱相同：{norm_name}",
                forbid_tax_conflict=True,
            )
        # 僅當該名稱唯一對應單一統編群組時，才把缺統編節點掛入該群組。
        if len(tax_roots) == 1 and taxless_keys:
            tax_rep = next(iter(tax_roots.values()))
            try_link(
                tax_rep,
                taxless_keys[0],
                "normalized_name",
                0.95,
                f"正規化名稱相同：{norm_name}",
                forbid_tax_conflict=True,
            )

    # 3-5. 成對檢查同負責人＋同地址、同負責人＋品牌相似、同縣市高度相似
    for i, ka in enumerate(keys):
        na = nodes[ka]
        for kb in keys[i + 1 :]:
            if uf.find(ka) == uf.find(kb):
                continue
            nb = nodes[kb]
            shared_reps = na.representatives & nb.representatives
            shared_buildings = na.building_keys & nb.building_keys
            if shared_reps and shared_buildings:
                rep = sorted(shared_reps)[0]
                bldg = sorted(shared_buildings)[0]
                try_link(
                    ka,
                    kb,
                    "shared_rep_and_address",
                    0.92,
                    f"同負責人（{rep}）且同建築物（{bldg}）",
                )
                continue

            if shared_reps and len(na.brand_stem) >= 2 and len(nb.brand_stem) >= 2:
                ratio = fuzz.ratio(na.brand_stem, nb.brand_stem)
                if ratio >= 75:
                    rep = sorted(shared_reps)[0]
                    try_link(
                        ka,
                        kb,
                        "shared_rep_brand",
                        0.88,
                        f"同負責人（{rep}）且品牌詞幹相似度 {ratio:.0f}（{na.brand_stem} / {nb.brand_stem}）",
                    )
                    continue

            shared_counties = na.counties & nb.counties
            if shared_counties and len(na.brand_stem) >= 3 and len(nb.brand_stem) >= 3:
                ratio = fuzz.ratio(na.brand_stem, nb.brand_stem)
                if ratio >= 90:
                    county = sorted(shared_counties)[0]
                    try_link(
                        ka,
                        kb,
                        "fuzzy_name_same_county",
                        (ratio / 100.0) * 0.85,
                        f"同縣市（{county}）且品牌詞幹高度相似 {ratio:.0f}（{na.brand_stem} / {nb.brand_stem}）",
                        forbid_tax_conflict=True,
                    )

    # 彙整每個 Union-Find 群組
    groups: dict[str, list[str]] = defaultdict(list)
    for k in keys:
        groups[uf.find(k)].append(k)

    # 建立 WDA 索引，支援統編或正規化名稱比對
    wda_by_tax: dict[str, list[WdaAgencyRecord]] = defaultdict(list)
    wda_by_name: dict[str, list[WdaAgencyRecord]] = defaultdict(list)
    for rec in wda_list:
        if rec.tax_id:
            wda_by_tax[rec.tax_id.strip()].append(rec)
        if norm := normalize_tw_name(rec.agency_name):
            wda_by_name[norm].append(rec)

    clusters: list[CanonicalEntityCluster] = []
    for root in sorted(groups.keys()):
        member_keys = sorted(groups[root])
        member_set = set(member_keys)
        tax_ids: set[str] = set()
        aliases: set[str] = set()
        entity_types: set[EntityType] = set()
        representatives: set[str] = set()
        addresses: set[str] = set()
        tender_count = 0
        total_amount = 0

        for mk in member_keys:
            node = nodes[mk]
            tax_ids.update(node.tax_ids)
            aliases.update(node.aliases)
            entity_types.update(node.entity_types)
            representatives.update(node.representatives)
            addresses.update(node.addresses)
            tender_count += node.tender_count
            total_amount += node.total_award_amount_ntd

        primary_node = max(
            (nodes[mk] for mk in member_keys),
            key=lambda n: (n.tender_count, n.total_award_amount_ntd, len(n.display_name)),
        )
        cluster_edges = [e for e in edges if e.left_key in member_set and e.right_key in member_set]

        matched_wda: list[WdaAgencyRecord] = []
        seen_wda_keys: set[tuple[str | None, str, str | None]] = set()
        for tid in tax_ids:
            for rec in wda_by_tax.get(tid, []):
                sig = (rec.license_no, rec.agency_name, rec.evaluation_year)
                if sig not in seen_wda_keys:
                    seen_wda_keys.add(sig)
                    matched_wda.append(rec)
        for alias in aliases:
            for rec in wda_by_name.get(normalize_tw_name(alias), []):
                sig = (rec.license_no, rec.agency_name, rec.evaluation_year)
                if sig not in seen_wda_keys:
                    seen_wda_keys.add(sig)
                    matched_wda.append(rec)

        if matched_wda:
            wda_status = "licensed_matched"
        elif entity_types and entity_types.issubset({"cooperative", "business", "other"}):
            wda_status = "unmatched_non_broker"
        else:
            wda_status = "unmatched_company"

        if tax_ids:
            cluster_id = f"ent_{sorted(tax_ids)[0]}"
        else:
            # 無統編群組改採完整正規化名稱雜湊，避免截斷前 16 字導致不同實體撞號。
            full_norm = normalize_tw_name(primary_node.display_name)
            digest = hashlib.sha256(full_norm.encode("utf-8")).hexdigest()[:12]
            cluster_id = f"ent_name_{digest}"
        clusters.append(
            CanonicalEntityCluster(
                cluster_id=cluster_id,
                canonical_name=primary_node.display_name,
                brand_stem=primary_node.brand_stem,
                tax_ids=sorted(tax_ids),
                aliases=sorted(aliases),
                entity_types=sorted(entity_types),
                representatives=sorted(representatives),
                addresses=sorted(addresses),
                tender_count=tender_count,
                total_award_amount_ntd=total_amount,
                wda_status=wda_status,
                wda_records=matched_wda,
                edges=cluster_edges,
            )
        )

    return sorted(
        clusters,
        key=lambda c: (c.total_award_amount_ntd, c.tender_count, c.canonical_name),
        reverse=True,
    )


def render_entity_report_markdown(clusters: list[CanonicalEntityCluster]) -> str:
    """產出人類好讀的實體對齊摘要報告。"""
    type_counter: Counter[str] = Counter()
    wda_counter: Counter[str] = Counter()
    multi_clusters = [c for c in clusters if len(c.tax_ids) > 1 or len(c.aliases) > 1]

    for c in clusters:
        wda_counter[c.wda_status] += 1
        for et in c.entity_types:
            type_counter[et] += 1

    lines = [
        "# 台灣照護標案廠商實體對齊報告",
        "",
        f"- 群組總數：**{len(clusters)}**",
        f"- 多實體／別名合併群組：**{len(multi_clusters)}**",
        f"- 標案總金額合計：**NT$ {sum(c.total_award_amount_ntd for c in clusters):,}**",
        "",
        "## 組織型態分佈",
        "",
        "| 型態 | 群組數 |",
        "| :--- | ---: |",
    ]
    for et in ("company", "business", "cooperative", "other"):
        lines.append(f"| `{et}` | {type_counter.get(et, 0)} |")

    lines.extend(
        [
            "",
            "## 勞動部評鑑對齊狀態",
            "",
            "| 狀態 | 群組數 | 說明 |",
            "| :--- | ---: | :--- |",
            f"| `licensed_matched` | {wda_counter.get('licensed_matched', 0)} | 命中私立就服機構許可／評鑑名冊 |",
            f"| `unmatched_non_broker` | {wda_counter.get('unmatched_non_broker', 0)} | 勞動合作社／商業行號等，本就不在外勞仲介名單 |",
            f"| `unmatched_company` | {wda_counter.get('unmatched_company', 0)} | 一般公司，未命中本次載入之評鑑名冊 |",
            "",
            "## 多實體合併群組明細",
            "",
        ]
    )

    if not multi_clusters:
        lines.append("_本次樣本未發現需跨統編或跨別名合併之群組。_")
    else:
        for c in multi_clusters:
            safe_name = _redact_personal_ids(c.canonical_name)
            safe_cid = _redact_personal_ids(c.cluster_id)
            safe_aliases = [_redact_personal_ids(a) for a in c.aliases]
            lines.append(f"### {safe_name} (`{safe_cid}`)")
            lines.append(f"- 統編：{', '.join(c.tax_ids) or '無'}")
            lines.append(f"- 別名：{', '.join(safe_aliases)}")
            lines.append(f"- 型態：{', '.join(c.entity_types)}")
            for e in c.edges:
                lines.append(f"  - `{e.method}` ({e.score}): {_redact_personal_ids(e.rationale)}")
            lines.append("")

    lines.extend(
        [
            "## 前 15 名得標廠商（依總決標金額）",
            "",
            "| 廠商 | 型態 | 統編 | 標案數 | 總決標金額 (NT$) | WDA 狀態 |",
            "| :--- | :--- | :--- | ---: | ---: | :--- |",
        ]
    )
    for c in clusters[:15]:
        tax_str = ", ".join(c.tax_ids) or "—"
        type_str = "/".join(c.entity_types)
        safe_name = _redact_personal_ids(c.canonical_name)
        lines.append(
            f"| {safe_name} | `{type_str}` | `{tax_str}` | {c.tender_count} | {c.total_award_amount_ntd:,} | `{c.wda_status}` |"
        )
    lines.append("")
    return "\n".join(lines)
