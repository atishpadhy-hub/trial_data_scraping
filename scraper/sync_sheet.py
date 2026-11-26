"""Copy every CSV in data/ into a Google Sheet, one tab per CSV.

Needs two settings in the GitHub repo:
  secret   GOOGLE_SERVICE_ACCOUNT_JSON  - key file of a Google Cloud service account
  variable SHEET_ID                     - the ID in the Sheet's URL
and the Sheet must be shared with the service account's e-mail as Editor.
"""
import json
import os
import sys
from datetime import datetime, timezone

import gspread
import pandas as pd

from . import config

TAB_ORDER = ["state_monthly_additions", "state_cumulative", "national_progress",
             "national_solar_breakdown", "national_yearwise", "source_files", "check_results", "run_log"]


def main():
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    sheet_id = os.environ.get("SHEET_ID")
    if not key or not sheet_id:
        print("Sheet sync skipped: GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set")
        return 0
    gc = gspread.service_account_from_dict(json.loads(key))
    sh = gc.open_by_key(sheet_id)
    existing = {ws.title: ws for ws in sh.worksheets()}
    for name in TAB_ORDER:
        path = config.CSV[name]
        if not path.exists():
            continue
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        values = [df.columns.tolist()] + df.values.tolist()
        ws = existing.get(name) or sh.add_worksheet(title=name, rows=max(len(values), 100),
                                                    cols=max(len(df.columns), 10))
        ws.clear()
        ws.resize(rows=max(len(values), 2), cols=max(len(df.columns), 1))
        ws.update(values, "A1", value_input_option="USER_ENTERED")
        ws.freeze(rows=1)
        print(f"{name}: {len(df)} rows")
    about = existing.get("about") or sh.add_worksheet(title="about", rows=20, cols=2)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    about.update([
        ["Source", config.PAGE_URL],
        ["Repository", f"https://github.com/{repo}" if repo else ""],
        ["Last synced (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")],
        ["Note", "Tabs are overwritten from the repo's data/*.csv on every sync; edit copies, not these tabs."],
    ], "A1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
