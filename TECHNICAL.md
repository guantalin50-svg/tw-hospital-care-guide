# Technical Architecture (`hospital-care-guide`)

本文件記錄設計決策、資料坑點、排除替代方案，以及實際試跑結果。

## 1. 核心架構決策

### 1.1 不硬碰反爬蟲，把算力花在高語意混亂度
- 放棄硬爬 `web.pcc.gov.tw`（WAF）、`agent.wda.gov.tw`（圖形驗證碼）與直接限流網頁版的司法院檢索系統。
- 改採公開 API（`pcc-api.openfun.app`、`twcompany.openfun.app`）搭配本地磁碟快取與禮貌間隔；會員制或手動下載資料（司法院月包、WDA CSV、MOHW 清冊）統一以串流／本地載入器銜接。
- **排除方案**：導入 CAPTCHA 辨識或自動化繞過工具——違反合規與專案安全邊界，且工程維護成本遠大於資料價值。

### 1.2 PCC 決標解析陷阱：不可直接取 `brief.companies` 全部名單
- `pcc-api.openfun.app` 的 `brief.companies.names` 與 `ids` 同時混合**未得標投標商**與**得標廠商**。
- 必須透過 `name_key` 過濾含 `"得標廠商"` 的鍵值（如 `決標品項:第1品項:得標廠商1:得標廠商`），並優先以相同的 `投標廠商N` 索引配對 `id_key`；若出現複數決標或索引歧義，再退回查 `/api/tender` 明細確認 `是否得標 == "是"`。
- 同時排除 `brief.type` 含 `"無法決標"` 的流標／廢標紀錄，避免汙染得標金額統計。

### 1.3 台灣法人登記三種 API 回傳形狀正規化
實測 `twcompany.openfun.app/api/show/{tax_id}` 存在至少三種完全不同的欄位結構：
1. **公司（`company`）**：`公司名稱`、`代表人姓名`、`公司所在地`、`實收資本額(元)`／`資本總額(元)`、`所營事業資料`（二維陣列）、`董監事名單`。
2. **獨資／合夥商業登記（`business`）**：`商業名稱`、`負責人姓名`、`地址`、`資本額(元)`、`營業項目`（含 `\r\n\t` 的純文字區塊，須解析清理）。
3. **勞動合作社／其他非營利組織（`cooperative` / `other`）**：僅有 `名稱` 與 `資料來源`（常見 `register.good.nat.gov.tw`），通常無負責人與地址欄位。
- **關鍵影響**：無法假設所有標案廠商都有 `代表人` 或 `縣市地址`，實體對齊與 WDA 未命中分類都必須區分 `unmatched_non_broker`（合作社／企業社等非仲介名單對象）與 `unmatched_company`（一般公司卻未命中仲介評鑑）。

### 1.4 Union-Find 實體對齊與可解釋邊證據
- 先將名稱做 NFKC 正規化、去標點、`臺→台`，再剝除法律殼層（`股份有限公司`、`有限公司`、`企業社`、`有限責任`、`縣市+照顧服務勞動合作社`等）取得核心 `brand_stem`，並保留長度 `< 2` 不過度剝除的防呆。
- 地址拆成 `(full_normalized, building_key_without_floor)`，讓同棟不同樓層（如 1 樓 vs 3 樓，常見於家族或換殼關聯公司）能精準對應。
- 使用 Union-Find 分群並保留每條 `EntityMatchEdge` 的方法與分數：
  1. `exact_tax_id` (1.0)
  2. `normalized_name` (0.95)
  3. `shared_rep_and_address` (0.92)：同負責人＋同建築物
  4. `shared_rep_brand` (0.88)：同負責人＋`brand_stem` rapidfuzz >= 75（抓改名／子公司／跨合作社）
  5. `fuzzy_name_same_county` (`ratio/100 * 0.85`)：`brand_stem` >= 90 且長度 >= 3 且同縣市（避免短名誤併）
- **排除方案**：純以名稱編輯距離全域分群——容易將不同縣市的常見品牌（例如「安康」「康福」「慈愛」）誤併成同一集團。

### 1.5 裁判書「兩階段撈針＋逐字引句落地驗證」
- **Stage 1 確定性預篩（零 Token 消耗）**：擷取 `主文` 之前的當事人表頭，比對對齊後的廠商別名與詞幹（限長度 >= 3），同時計算車禍雜訊分數與照護疏失訊號分數。只有出現在表頭、命中廠商且含照護爭議詞、或高照護疏失低車禍雜訊的文件才會進入 LLM。
- **Stage 2 多代理分類＋獨立稽核**：`flash` 模型抽取含 `VerbatimQuote` 的 JSON；對陽性結果再派獨立模型複核。
- **Stage 3 確定性反幻覺檢核**：忽略空白與換行差異後，強制驗證每段 `evidence_quotes` 是否為原文子字串，並驗證邏輯不變式（例如 `is_company_defendant=True` 必須同時 `company_role=="defendant"` 且至少一條引句落地；`is_care_negligence_or_breach=True` 不可標為車禍求償或無關案件）。
- **排除方案**：直接把所有含「看護」的裁判書全文送給 LLM——Token 成本爆炸，且 95% 為車禍求償雜訊。

### 1.6 Track A 兩段分離「萃取→獨立驗證」協議
- Stage 1（搜尋與取件）將官網 PDF／HTML／圖片存至 `data/raw/hospital_fees/<id>/` 並計算 SHA-256。
- Stage 2（多模態 OCR 萃取）讀取原檔輸出 `HospitalFeeExtraction`。
- Stage 3（獨立驗證）使用零實作歷史的乾淨 Agent，只看原始檔案與 Stage 2 結果，逐欄位核對數字、春節規則、生效日，揪出幻覺與抄反。
- 最後以 `run_deterministic_fee_checks` 把關合理區間（12h 1,000–3,500、24h 1,800–5,500、伙食費 0–600、24h > 12h 且比值 1.2–2.3、春節倍率 1.2–3.0、證據錨點完整性），若發現重大異常自動將 verdict 升為 `needs_correction`。
- 遇反爬蟲、登入牆或找不到公開收費表時，誠實記錄 `unverifiable`，絕不捏造價格。

## 2. 實測結果（2026-12-30 試跑）

### 2.1 Track B：真實政府開放資料與實體對齊

以本地快取之 6 頁 `pcc-api.openfun.app` 查詢結果（`住院看護`、`病患看護`、`照顧服務員`、`病患服務員`）離線彙整並串接 `twcompany.openfun.app`：

- **決標得標紀錄**：**354** 筆（去重後），涵蓋 **82** 組 8 碼統一編號。
- **商工／行號補齊**：成功補齊 **21** 筆登記資料（`business` **11** 筆、`company` **10** 筆）；醫院、基金會、協會與部分合作社未見於該 API 或未排入前 35 大金額查詢範圍。
- **實體對齊群組**：**242** 個群組（標案總決標金額合計 **NT$ 2,889,894,398**）：
  - `company`：**36**（例：慈惠實業有限公司、護康人力資源管理顧問有限公司、萬洲通國際企業股份有限公司）
  - `business`：**23**（例：泓福企業行、力豪企業社、宏佑企業社、慈心企業社、君安實業、崇恩行）
  - `cooperative`：**7**（例：有限責任新北市全人長照服務勞動合作社、有限責任臺北市仁光照顧服務勞動合作社等）
  - `other`：**176**（醫院、財團／社團法人、大學與自然人承攬者）
- **WDA 評鑑對齊狀態（未載入外部 WDA CSV 時之分類驗證）**：`unmatched_non_broker` **206** 個群組、`unmatched_company` **36** 個群組（註：`unmatched_non_broker` 合併計入 `other` 176、`business` 23 與 `cooperative` 7 等非公司群組，並非依廠商型態統計之得標件數占比，尚不足以據此推論多數標案由哪一型態廠商得標）。
- **關鍵實體對齊觀察**：
  - **保守防誤併（衝突統編）**：`忻安企業社` 橫跨兩組真實統編（`00626079`、`85493271`）；為避免單憑同名硬併不同法人／業主，系統已禁止僅依 `normalized_name` 合併衝突統編，改列為待人工覆核候選。
  - **保守防誤併**：`惟心有限公司`（統編 `66702018`，NT$29.78M）與 `有限責任新北市惟心照護服務勞動合作社`（統編 `91668039`，NT$2.77M）皆剝出相同 `brand_stem="惟心"`，但因合作社無公開代表人資料且詞幹長度僅 2 字，系統保守拒絕自動合併，列為高價值人工複核候選。
  - **跨組織型態同品牌**：`日寶事業有限公司`（`28105167`）與 `社團法人日寶長期照護社會福利事業協會`（`82538084`）同時出現在看護標案。
- **實測資料衛生與限流坑點**：
  - 部分政府機關在個人照服員標案的 `vendor_name` 直接填入自然人身分證字號（本次樣本共 94 筆）；所有公開報表與 Git 提交均嚴格避免收錄或印出個資（含 `pcc_awards.json`、`entity_clusters.json` 與含代表人／董監事／地址之完整 `companies_local.json` 改列 `.gitignore` 僅保留本地，公開版 `companies.json` 移除上述自然人與完整地址欄位）。
  - `pcc-api.openfun.app` 在連續多查詢高頻連打時會回傳 `HTTP 429 Too Many Requests`，已將 `PccClient` 預設 `min_interval_sec` 由 `0.25s` 調升至 `1.0s`。
- **裁判書 Stage 1 預篩 CLI 驗證**：以 `data/fixtures/sample_judgments.jsonl`（12 筆）搭配真實 `entity_clusters.json` 實測，送交 LLM 3 筆、濾除雜訊 9 筆（降噪率 **75.0%**）；搭配完整 fixture 廠商群組的 pytest 則達 **5/5 陽性召回率 100%** 且 **5/5 車禍雜訊全數攔截**。

### 2.2 Track A：3 家醫學中心多模態萃取＋獨立反幻覺驗證試點

| 醫院 | 原始檔 | 服務模式 | 12h (NT$) | 24h (NT$) | 春節規則 | 獨立驗證判定 | 確定性警告 | 總 Token (含快取讀取) |
| :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- | ---: |
| 臺北榮民總醫院 (`vghtpe`) | `fee_notice.pdf` (2 頁, 979 KB) | `both` | 1,800 | 3,000 | 初一～初三 ×2.0（註記僅列於 24h 班備註 3） | `verified` | OK | 522,988（快取 379,036） |
| 林口長庚紀念醫院 (`cgmh_linkou`) | `fee_page.html` (60 KB) | `shared_integrated` | — | — | `not_specified` | `verified` | OK | 1,475,849（快取 1,237,163） |
| 臺大醫院 (`ntuh`) | `integrated_care_flyer_20260603.pdf` (1 頁, 601 KB)* | `shared_integrated` | — | — | `not_specified` | `unverifiable` | 缺具體金額、`擬由本院支應` 非確切核定、限 8C/8D/15B 病房、日期 113.08.12 | 314,353**（快取 243,352） |

\* 臺大另已下載兩份官方佐證 PDF 至 `data/raw/hospital_fees/ntuh/`（`self_pay_fee_schedule.pdf` 版次 `115.12.01` 第 14 頁項次 628 明載 `000Z7033 住院整合照護輔佐服務費(天) 900`；`integrated_care_flyer_20240812.pdf` 明載 900 元/天由院方吸收）。獨立驗證 Agent 嚴格只看單一送審傳單，故因該傳單未寫數字而誠實判定 `unverifiable`，成功示範零幻覺守門機制。  
\** `ntuh` 透過 `pre_discovered` 重用已下載原檔，僅計算 Extract + Verify 階段 Token。

- **跨主線意外收穫（有機交叉印證）**：臺北榮總 115.02.01 官方收費辦法 PDF 明載兩家合約廠商——**仁光照顧服務勞動社**（中正樓）與**萬洲通國際企業股份有限公司**（思源樓等四棟），兩者皆獨立出現在 Track B 的 g0v PCC 標案群組中（`有限責任臺北市仁光照顧服務勞動合作社` 4 標；`萬洲通國際企業股份有限公司` 18 標、總金額 **NT$ 150,900,000** 高居第 3 名）。
- **Token 預算實測建議**：`run_workflow` 的 `total_tokens` 計入 `cache_read_tokens`（實測佔比約 **72%–84%**），單家醫院跑完 Discover + Extract + Verify 約需 **0.5M–1.5M tokens**；擴大至 25 家醫院時建議分批執行（例如每批 5 家）並設定每批 `max_tokens >= 8,000,000`。

### 2.3 自動化驗收測試

- `uv run pytest -v`：**19 passed**（含 TWCompany 三種形狀解析、PCC 排除落選與流標、Union-Find 分群 P/R=1.0 與 WDA 狀態分類、裁判書 Stage 1 召回率／逐字引句防幻覺／F1 工具、Track A 確定性檢核與 verdict 強制升級，以及靜態網站建置與隱私洩漏阻斷測試）。
- `uv run hcg verify-fees`：3 家醫學中心輸出表格正常，無異常崩潰。

### 2.4 靜態網站與 Cloudflare Pages Direct Upload

- 新增 `uv run hcg build-site --output site/dist`（[site_builder.py](src/hospital_care_guide/site_builder.py)）：
  - 來源僅取去個資的 `hospital_targets.json`、`data/processed/hospital_fees/*.json`、`entity_resolution_report.md` 與 `companies.json` 筆數，**不讀取**含自然人身分證字號的 `pcc_awards.json` 與 `entity_clusters.json`。
  - 移除每筆證據錨點中的本機 `artifact_path`，只保留公開 `source_url`、SHA-256、頁碼與逐字引句。
  - **Fail-closed 隱私閘門**：每次建置強制掃描所有 `.html`/`.css`/`.js`/`.json`/`.txt`/`_headers`，命中 `sunpochin`（不分大小寫）、`/Users/`、`C:\Users\`、`github.com/`、`@gmail.com` 或 ROC 身分證字號樣式即拋出例外中止。
- 部署策略：採用 **Cloudflare Pages Direct Upload**（專案名 `tw-hospital-care-guide`，以 `--force` 建立真正 Pages 專案以避免 Wrangler v4 導向 `*.workers.dev`），無 GitHub 整合，正式網址為 `https://tw-hospital-care-guide.pages.dev`（搭配 `_headers` CSP、`Referrer-Policy: no-referrer` 與 `robots.txt` `Disallow: /`）。
- 排除方案：Vercel（Hobby 預設預覽網址會帶 `<username>-projects`）及 Cloudflare Workers `*.workers.dev`（帳號層級子網域容易暴露 Email 前綴）。

### 2.5 第二批擴充實測（2026-12-30）

- **Track A 多檔交叉佐證與新批次（6 家合計 6,344,331 tokens，其中快取讀取 5,218,256 / 82.2%）**：
  - `hospital_fee_workflow.py` 擴充支援 `pre_discovered.artifacts` 多檔佐證清單；臺大醫院（`ntuh`）同時送審兩份整合照護宣導單與 `self_pay_fee_schedule.pdf`（項次 628，`000Z7033`），驗證結果由 `unverifiable` 提升為 **`verified`**（`shared_integrated`）。
  - 新增 5 家醫學中心：`skh`（新光，**12h NT$1,700 / 24h NT$2,800**，春節除夕 08:00 至初四 08:00 ×2，`verified`）、`mmh`（馬偕，`shared_integrated`，`verified`，0 issues）、`femh`（亞東，`shared_integrated`，`verified`）、`wanfang`（萬芳，`shared_integrated`，`verified`），以及 `tsgh`（三總，未取得公開收費原檔，誠實判定 `unverifiable`）。
  - 累積涵蓋 **8 / 25** 家醫院，其中 **7** 家通過獨立驗證。
- **Track B 商工補齊與實體對齊更新**：
  - 執行 `uv run hcg enrich-companies --limit 85` 新增查詢 **21** 筆，累積 **42** 筆商工／合作社登記資料（`companies.json`）。
  - 重跑 `resolve-entities` 後 `cooperative` 群組由 **6 → 7**、`other` 由 **177 → 176**（總群組數維持 241）。
- **CI 與展示站強化**：
  - 新增 `.github/workflows/ci.yml`（執行 `uv run pytest -v`、`uv run hcg verify-fees` 與 `uv run hcg build-site --output site/dist` 隱私檢查）。
  - 靜態網站加入醫院卡片「標案交叉印證」標籤、商工登記補齊筆數與高價值人工複核候選群組區塊。
- **尚未取得之外部手動／會員下載資料**（依安全規範不繞過驗證碼或登入牆）：勞動部 `data.gov.tw` 私立就服機構評鑑 CSV/JSON、衛福部住院整合照護正式名單與司法院裁判書開放資料月包，待手動下載匯入後即可啟用對應連接器。
