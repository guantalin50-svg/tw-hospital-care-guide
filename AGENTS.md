# Repository Conventions (`hospital-care-guide`)

## Environment & Commands
- Python is pinned to `3.13` via `.python-version` (system default `python3` may be newer and lack wheels).
- Install / sync: `uv sync --python 3.13`
- Run tests: `uv run pytest -v`
- Run CLI: `uv run hcg --help`

## Data Safety & Access Rules
- Private repository (`sunpochin/tw-hospital-care-guide`): keep the repo private unless explicitly requested otherwise; never commit raw downloads (`data/raw/`) or PII.
- Keep large raw downloads and archives under `data/raw/` (gitignored). Small benchmark fixtures live in `data/fixtures/` and curated JSON/Markdown summaries in `data/processed/`.
- **Never** bypass CAPTCHAs, Cloudflare challenges, anti-bot gates, or member-only logins (e.g., `agent.wda.gov.tw` CAPTCHA, `opendata.judicial.gov.tw` login). Use documented open APIs (`pcc-api.openfun.app`, `twcompany.openfun.app`) or local drop-in file loaders for manual/member downloads.

## Code Conventions
- Strictly typed Pydantic v2 models under `src/hospital_care_guide/schemas/`.
- Concise Traditional Chinese Why-Not-What comments on non-obvious decisions, pitfalls, and invariants (do not include prefixes like `繁體中文註解：`).
- Never fabricate hospital fees, quotes, or tax IDs; mark unreachable or missing sources honestly as `unverifiable`.
