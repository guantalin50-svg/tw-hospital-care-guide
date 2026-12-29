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

## 2. 實測結果（試跑後補齊）

_待 Track B 真實資料執行與 Track A 3 家醫學中心試點完成後回填。_
