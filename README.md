# MNRE state-wise renewable energy capacity – monthly scraper

Collects MNRE's **Physical Achievements** data every month:
<https://mnre.gov.in/documents/guidelines/physical-achievements-kzN2kTMtQWa?pageTitle=Physical-Achievements>

The page is rendered from MNRE's CMS API, so the scraper reads the API rather than the HTML:

| What | Where it comes from |
|---|---|
| National tables | `https://mnre.gov.in/cms/wp-json/post-page/post?id=19679` (page blocks, HTML tables) |
| State-wise PDF | page block of type PDF → `post-page/post?id=<doc>` → `acf_data.pdf.url` |
| Older state-wise PDFs still in the CMS | `wp/v2/search?search=State wise RE Installed Capacity` |

## Outputs (`data/`, one growing CSV per table)

| File | One row per | Notes |
|---|---|---|
| `state_cumulative.csv` | as-on date × state × technology | From the state-wise PDF. MW. `level` = component / subtotal / technology / total — don't sum across levels. Blank PDF cells are stored as 0. |
| `state_monthly_additions.csv` | as-on date × state × technology | Derived: cumulative minus the previous available month. `months_covered` > 1 means a gap in MNRE's published series. |
| `national_progress.csv` | as-on date × sector | Month, FY-to-date and cumulative MW from the page. |
| `national_solar_breakdown.csv` | as-on date × solar component | GW, as published under the table. |
| `national_yearwise.csv` | as-on date × sector × financial year | Year-wise additions table, snapshot each month. |
| `source_files.csv` | source document processed | URL, CMS modified time, SHA-256, raw copy path, status. |
| `check_results.csv` | data check | Every check, with the % of total. |
| `run_log.csv` | run | Status, counts, notes, link to the Actions run. |

Raw copies of every PDF and API response are in `raw/pdf/` and `raw/cms/`, named `<as-on date>_doc<id>_<hash>`.

## Schedule
Daily at 09:00 IST from the 8th to the 25th of each month (MNRE's release calendar says "by the 15th"),
plus **Actions → Scrape MNRE… → Run workflow** by hand.

## Duplicates and revisions
- A source document is skipped if the same CMS document, PDF URL and CMS modified time were already processed.
- A PDF with a SHA-256 already loaded is recorded as `duplicate_file` and not loaded again.
- Rows are keyed on the as-on date read **from the PDF itself** (CMS titles and slugs have been wrong). A new file for an
  existing date replaces that date's rows and is logged as `revised`.
- Commits happen only when files changed.

## Data checks
Each check compares a sum of parts with a reported total, as a percentage. **Pass = 100 % ± 0.5 %, or within 0.05 MW**
(tolerances in `scraper/config.py`).

| Check | Severity |
|---|---|
| Solar + wind + bio-power + small hydro + large hydro = Total RE, for every state and the PDF Total row | red |
| Solar components = Solar total; Bio-power components = Bio-power total (every state) | red |
| Sum of states = PDF Total row (every column) | red |
| PDF Total row = national cumulative table (same month) | red |
| National table: technologies = Sub Total; Sub Total + Large Hydro = Total RE; + Nuclear = Total Non-Fossil | red |
| Year-wise table: technologies = Total for every year | red |
| Year-wise table: years add up to the cumulative column | warning |
| State additions for the month = national month addition | warning |

A **red** failure makes the run fail. The item that failed is not written to the CSVs; its raw files go to `raw/_failed/<run id>/`,
and a GitHub Issue is opened with the check table. Items that fail checks are not re-tried automatically; run the
workflow by hand with **retry_failed** ticked once fixed. Warnings are recorded and shown in the run summary.

## Alerts
- Failed run → GitHub Issue + GitHub's own failure e-mail.
- No state-wise data for the previous month after the 20th → one "not yet published" issue (the scraper is fine; MNRE is late).

## Google Sheet
Sheet: <https://docs.google.com/spreadsheets/d/11wfGMaV5U46rXZSKj9VVbqk0315umBZ9O4A9yCOLlfc/edit> (one tab per CSV, plus `about`).

`scraper/sync_sheet.py` overwrites those tabs after each run that brings new data (and on every manual run).
To switch it on:
1. In Google Cloud, create a service account, enable the Google Sheets API, and download a JSON key.
2. Share the Sheet with the service account's e-mail as **Editor**.
3. In GitHub: Settings → Secrets and variables → Actions → New repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` = the key file's contents.
4. Optional: repository variable `SHEET_ID` to point at a different Sheet.

Without the secret the step is skipped and the run stays green.

## Local test against saved responses
`python -m scraper.run --replay <dir>` reads responses from `<dir>/index.json` (URL → file) instead of the web.
