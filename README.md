<!-- 檔案用途：公開專案入口與快速開始；所在層：根目錄；主要關聯：CONTRIBUTING.md、AGENTS.md、TECHNICAL.md。 -->
# Taiwan Hospital Caregiving Unstructured Data Pipeline (`tw-hospital-care-guide`)

**Reproducible, verification-first pipeline for Taiwan hospital caregiving fees & public procurement data — with zero CAPTCHA bypassing.**

[![CI](https://img.shields.io/github/actions/workflow/status/sunpochin/tw-hospital-care-guide/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/sunpochin/tw-hospital-care-guide/actions)
![Python](https://img.shields.io/badge/python-3.13%20(uv)-0ea5e9?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-3b82f6?style=flat-square)
[![Live Guide](https://img.shields.io/badge/live%20guide-pages.dev-10b981?style=flat-square)](https://tw-hospital-care-guide.pages.dev)

[Live Demo](https://tw-hospital-care-guide.pages.dev) · [Contributing](CONTRIBUTING.md) · [Conventions](AGENTS.md) · [Architecture](TECHNICAL.md) · [Issues](https://github.com/sunpochin/tw-hospital-care-guide/issues)

> **線上展示 / Live Site**: https://tw-hospital-care-guide.pages.dev — 透過此頁面即可直接瀏覽目前 8 家醫學中心的看護收費驗證結果與廠商對齊摘要，快速了解每一份貢獻將呈現給使用者的成果。

本地端可重現的「台灣醫院照護非結構化資料管線」，結合 Python (`uv`) 確定性資料工程與 Antigravity 多代理工作流，專注於高含金量的兩條主線，不與政府網站驗證碼或 WAF 硬碰硬：

- **Track A（多模態收費表萃取＋獨立驗證）**：搜尋台灣醫學中心／區域醫院官網的住院看護／照服員收費標準，保留原始檔與 SHA-256，由視覺模型抽取結構化 JSON（12h／24h、伙食費、春節加倍規則、生效日期），再交由零歷史上下文的獨立驗證 Agent 對照原檔抓幻覺，並跑確定性範圍與跨欄位檢核。
- **Track B（跨資料集廠商實體對齊＋裁判書撈針）**：串接 g0v / OpenFun 標案 API 與台灣公司資料 API，整合勞動部評鑑開放資料，處理「公司／行號／勞動合作社」三種迥異結構與改名換殼對齊；對司法院裁判書開放資料執行「兩階段過濾＋逐字引句驗證」，把 95% 車禍求償雜訊濾掉，精準撈出照護疏失／違約案件。

## 五大資料來源矩陣

| 資料來源 | 取得策略 | 狀態 |
| :--- | :--- | :--- |
| 1. 衛福部「住院整合照護」名單 | 本地檔案匯入器（CSV / JSON / 多頁 PDF） | 支援（`connectors/mohw.py`） |
| 2. 勞動部「私立就服機構評鑑」 | `data.gov.tw` 開放資料本地匯入（不碰驗證碼） | 支援（`connectors/wda.py`） |
| 3. 政府電子採購網（看護標案） | `pcc-api.openfun.app` + 磁碟快取 | 支援（`hcg fetch-pcc`） |
| 4. 司法院裁判書系統 | 開放資料 `.json` / `.jsonl` / `.zip` 串流匯入 | 支援（`hcg prefilter-judgments`） |
| 5. 各醫院官網「收費標準」 | 多代理搜尋＋多模態 OCR＋獨立反幻覺驗證 | 支援（`workflows/hospital_fee_workflow.py`） |

> 另搭配 `twcompany.openfun.app` 補齊經濟部商工登記、商業登記與內政部合作社名冊資料。

## Quickstart

```bash
# 1. 同步 Python 3.13 環境
uv sync --python 3.13

# 2. 跑自動化驗收測試（實體對齊、裁判書撈針與逐字驗證、收費檢核）
uv run pytest -v

# 3. Track B：抓真實看護決標標案 → 查商工／合作社登記 → 實體對齊報告
uv run hcg fetch-pcc --queries 住院看護,病患看護 --max-pages 2
uv run hcg enrich-companies --limit 35
uv run hcg resolve-entities
# （若已下載 data.gov.tw 評鑑 CSV/JSON，可加 --wda-file path/to/wda.csv）

# 4. Track B：對本地裁判書檔案（或測試 fixture）跑第一階段雜訊過濾
uv run hcg prefilter-judgments --input data/fixtures/sample_judgments.jsonl

# 5. Track A：檢核已完成萃取與驗證的醫院收費 JSON
uv run hcg verify-fees

# 6. 建置去識別化靜態網站（含 fail-closed 隱私洩漏檢查）並部署至 Cloudflare Pages
uv run hcg build-site --output site/dist \
  && npx wrangler pages deploy site/dist --project-name tw-hospital-care-guide --branch main
```

## 線上展示（Cloudflare Pages）

- 正式網址：https://tw-hospital-care-guide.pages.dev（Direct Upload，未綁定 GitHub 整合，網址與標頭均不含帳號名稱）
- 建置輸出目錄：`site/dist/`（已列入 `.gitignore`）
- 隱私檢查閘門：`src/hospital_care_guide/site_builder.py` 的 `assert_no_privacy_leaks` 會於每次建置末尾阻斷 `sunpochin`、`/Users/`、`github.com/`、`@gmail.com` 與台灣身分證字號格式，並自動移除 `artifact_path`。

## Antigravity Multi-Agent Workflows

- **Track A（醫院官網收費表）**：`src/hospital_care_guide/workflows/hospital_fee_workflow.py`
  - 預設先跑 3 家醫學中心試點（`ntuh`, `vghtpe`, `cgmh_linkou`）；擴大至 25 家時只需傳入對應 `hospital_ids`（清單見 `workflows/hospital_targets.json`）。
- **Track B（裁判書 LLM 撈針＋獨立稽核）**：`src/hospital_care_guide/workflows/judgment_triage_workflow.py`
  - 讀取 `data/processed/judgment_candidates.jsonl`，平行抽取含逐字引句的判決結果，對陽性案件再派發獨立稽核 Agent，最後跑確定性引句落地驗證。

## 目錄結構

- `src/hospital_care_guide/schemas/`：Pydantic v2 嚴格資料結構
- `src/hospital_care_guide/connectors/`：PCC、TWCompany、WDA、MOHW、司法院開放資料連接器
- `src/hospital_care_guide/pipelines/`：實體對齊、裁判書兩階段過濾與驗證、收費確定性檢核
- `src/hospital_care_guide/workflows/`：25 家目標醫院清單與 `run_workflow` 多代理腳本
- `data/fixtures/`：黃金標準驗收測試資料
- `data/processed/`：可追蹤的彙整輸出與報告
- `data/raw/`：原始 API 快取、PDF、截圖（已 gitignore）

## Contributing

Contributions are very welcome! Visit the live site at https://tw-hospital-care-guide.pages.dev to see what your contributions help build. All unit tests run offline with `uv run pytest -v` and require no API keys or scraping.

- **Submit or correct a hospital fee standard**: Open a [Hospital Fee Update issue](.github/ISSUE_TEMPLATE/hospital-fee.yml) with the official URL and verbatim quote.
- **Improve connectors, tests, or UI**: See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, good first contributions, and the PR checklist.
- **Data safety rules**: Please read [AGENTS.md](AGENTS.md) before opening a PR (never bypass CAPTCHAs, never commit `data/raw/` or PII).

## License

[MIT](LICENSE) © 2026 sunpochin
