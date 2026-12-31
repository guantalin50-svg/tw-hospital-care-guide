<!-- 檔案用途：開源貢獻者指南與快速上手；所在層：根目錄；主要關聯：AGENTS.md、TECHNICAL.md、tests/。 -->
# Contributing to `tw-hospital-care-guide`

Thank you for helping make Taiwan hospital caregiving fee standards and public procurement data transparent, verifiable, and easy to inspect!

This project combines deterministic Python (`uv`, Pydantic v2) data pipelines with multi-agent verification workflows. All unit tests run completely offline without API keys or government site scraping.

Before proposing changes, please read [AGENTS.md](AGENTS.md) for repository conventions and data safety rules.

## Quick Start

1. Install [uv](https://docs.astral.sh/uv/) and ensure Python `3.13` is available (pinned via `.python-version`).
2. Fork and clone the repository, then run:
   ```sh
   uv sync --python 3.13
   uv run pytest -v
   uv run hcg verify-fees
   uv run hcg build-site --output site/dist
   ```
3. Read [TECHNICAL.md](TECHNICAL.md) and only the module area you are changing.

## Good First Contributions

- **Submit or verify hospital fee standards**: Use the [Hospital Fee Update issue template](.github/ISSUE_TEMPLATE/hospital-fee.yml) to share an official PDF/webpage URL, effective date, and verbatim quote for a medical center or regional hospital.
- **Expand open-data connectors**: Improve local drop-in parsers in `src/hospital_care_guide/connectors/` (MOHW integrated care lists, WDA `data.gov.tw` evaluations, Judicial Yuan open data).
- **Add golden fixtures & tests**: Add anonymized/synthetic test cases in `data/fixtures/` and unit tests in `tests/`.
- **Improve the static guide UI**: Polish accessibility, filtering, or mobile layout under `src/hospital_care_guide/site_assets/`.

## Core Architecture & Data Safety Rules

- **Never bypass CAPTCHAs or logins**: Do not bypass CAPTCHAs, Cloudflare challenges, anti-bot gates, or member-only logins (e.g., `agent.wda.gov.tw`, `opendata.judicial.gov.tw`). Use documented open APIs (`pcc-api.openfun.app`, `twcompany.openfun.app`) or local drop-in file loaders.
- **No fabricated data or PII**: Never fabricate hospital fees, verbatim quotes, or tax IDs. Mark unreachable or missing sources honestly as `unverifiable`. Never commit raw downloads (`data/raw/`), secrets, local home paths, or PII.
- **Strictly typed schemas**: Define or update data structures with Pydantic v2 in `src/hospital_care_guide/schemas/`.
- **Fail-closed privacy gate**: Keep `assert_no_privacy_leaks` in `src/hospital_care_guide/site_builder.py` green when changing static site assets or processed outputs.
- **Concise Why-Not-What comments**: Add brief Traditional Chinese comments for non-obvious decisions, pitfalls, and invariants.

## Pull Request Checklist

- [ ] Work on a feature branch off `main`.
- [ ] Run `uv run pytest -v`, `uv run hcg verify-fees`, and `uv run hcg build-site --output site/dist` after your final edit.
- [ ] Use relative paths (e.g., `data/raw/...`) rather than local `/Users/...` paths in any committed JSON or docs.
- [ ] Explain **why** in your PR description, cite official source URLs for any fee updates, and report exact test outputs.
- [ ] Disclose any AI assistance and keep the PR focused on a single clear change.
