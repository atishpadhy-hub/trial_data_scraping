"""Scrape MNRE Physical Achievements, check the data, and update the CSVs.

Usage:
    python -m scraper.run                  # live
    python -m scraper.run --replay DIR     # offline test against saved responses
    python -m scraper.run --retry-failed   # re-try items that failed checks before

Exit code 1 (a red GitHub Actions run) when a fetch/parse error happens or any
data check fails. Items that pass are still saved; items that fail are kept only
as raw copies under raw/_failed/<run_id>/.
"""
import argparse
import hashlib
import json
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone, date

import pandas as pd

from . import config, checks
from .fetch import Fetcher, FetchError, post_url, page_lookup_url, search_url
from .parse import parse_page, parse_state_pdf, state_doc_ids_from_page, ParseError

IST = timezone(timedelta(hours=5, minutes=30))


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_csv(name) -> pd.DataFrame:
    p = config.CSV[name]
    if p.exists() and p.stat().st_size:
        return pd.read_csv(p, dtype=str, keep_default_na=False)
    return pd.DataFrame()


def write_csv(name, df: pd.DataFrame):
    config.DATA.mkdir(parents=True, exist_ok=True)
    df.to_csv(config.CSV[name], index=False)


def append_csv(name, rows: list[dict]):
    if not rows:
        return
    old = read_csv(name)
    new = pd.DataFrame(rows).astype(str)
    write_csv(name, pd.concat([old, new], ignore_index=True) if len(old) else new)


def upsert_csv(name, rows: list[dict], key_col: str, key_val: str, sort_cols: list[str]):
    """Replace all rows where key_col == key_val with `rows` (dedupe on re-runs/revisions)."""
    old = read_csv(name)
    if len(old) and key_col in old.columns:
        old = old[old[key_col] != key_val]
    new = pd.DataFrame(rows).astype(str)
    df = pd.concat([old, new], ignore_index=True) if len(old) else new
    df = df.sort_values(sort_cols, kind="stable")
    write_csv(name, df)


def save_raw(rel_path: str, data: bytes, failed_run: str | None = None):
    base = config.RAW / "_failed" / failed_run if failed_run else config.RAW
    p = base / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return str(p.relative_to(config.ROOT))


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def derive_additions():
    sc = read_csv("state_cumulative")
    if not len(sc):
        return
    sc["mw"] = sc["mw"].astype(float)
    sc["as_on_date"] = pd.to_datetime(sc["as_on_date"]).dt.date
    out = []
    for (state, tech), g in sc.sort_values("as_on_date").groupby(["state", "technology"], sort=True):
        g = g.reset_index(drop=True)
        for i in range(1, len(g)):
            prev, cur = g.iloc[i - 1], g.iloc[i]
            n = months_between(prev["as_on_date"], cur["as_on_date"])
            add = round(cur["mw"] - prev["mw"], 2)
            notes = []
            if n > 1:
                notes.append(f"covers {n} months (no data published in between)")
            if add < 0:
                notes.append("negative: MNRE revised earlier figures or reclassified capacity")
            out.append({
                "as_on_date": cur["as_on_date"].isoformat(),
                "prev_as_on_date": prev["as_on_date"].isoformat(),
                "months_covered": n,
                "state": state, "lgd_code": cur["lgd_code"],
                "technology": tech, "technology_group": cur["technology_group"], "level": cur["level"],
                "prev_cumulative_mw": prev["mw"], "cumulative_mw": cur["mw"], "addition_mw": add,
                "note": "; ".join(notes),
            })
    df = pd.DataFrame(out)
    if len(df):
        df = df.sort_values(["as_on_date", "state", "technology"])
    write_csv("state_monthly_additions", df)


def state_lgd_map(extra: list) -> dict:
    m = {}
    sc = read_csv("state_cumulative")
    if len(sc):
        for s, c in zip(sc["state"], sc["lgd_code"]):
            if c:
                m[s] = c
    for sp in extra:
        for s, c in zip(sp.rows["state"], sp.rows["lgd_code"]):
            if c:
                m[s] = c
    return m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay")
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--today", help="YYYY-MM-DD, for testing the late-release check")
    args = ap.parse_args(argv)

    run_id = os.environ.get("GITHUB_RUN_ID") or "local-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{os.environ.get('GITHUB_SERVER_URL')}/{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/{run_id}"
    trigger = os.environ.get("GITHUB_EVENT_NAME", "manual-local")
    started = now_utc()
    f = Fetcher(args.replay)

    all_checks, source_rows, messages = [], [], []
    loaded, failed_items, skipped = [], [], []
    page_as_on = ""
    error = None

    try:
        sources = read_csv("source_files")
        done_status = {"loaded", "revised", "duplicate_file"} | (set() if args.retry_failed else {"check_failed"})

        def seen(**kv):
            if not len(sources):
                return False
            m = sources["status"].isin(done_status)
            for k, v in kv.items():
                m &= sources[k] == str(v)
            return bool(m.any())

        # ---- page (national tables)
        try:
            lookup, _ = f.get_json(page_lookup_url())
            page_id = int(lookup[0]["id"])
        except (FetchError, KeyError, IndexError, ValueError, TypeError) as e:
            messages.append(f"page ID lookup failed ({e}); using {config.PAGE_ID_FALLBACK}")
            page_id = config.PAGE_ID_FALLBACK
        page_json, page_raw = f.get_json(post_url(page_id))
        pt = parse_page(page_json)
        page_as_on = pt.as_on.isoformat()
        page_hash = sha256(pt.html_for_hash.encode())
        nat_cum = checks.national_cumulative_by_state_key(pt)

        if seen(table="national_page", as_on_date=page_as_on, sha256=page_hash):
            skipped.append(f"national tables as on {page_as_on} (unchanged)")
        else:
            c = checks.check_page(pt)
            all_checks += c
            ok = not any(checks.blocking(x) for x in c)
            revised = len(sources) and bool(((sources.get("table") == "national_page")
                                             & (sources.get("as_on_date") == page_as_on)
                                             & sources["status"].isin({"loaded", "revised"})).any())
            raw_path = save_raw(f"cms/{page_as_on}_page{page_id}_{page_hash[:8]}.json", page_raw,
                                None if ok else run_id)
            status = ("revised" if revised else "loaded") if ok else "check_failed"
            source_rows.append({"table": "national_page", "as_on_date": page_as_on, "doc_id": page_id,
                                "title": "Physical Achievements page", "file_date": "",
                                "cms_modified": page_json["posts"].get("post_modified", ""),
                                "url": post_url(page_id), "sha256": page_hash, "bytes": len(page_raw),
                                "raw_copy": raw_path, "status": status, "run_id": run_id,
                                "recorded_utc": now_utc()})
            if ok:
                ts = now_utc()
                upsert_csv("national_progress",
                           [{"as_on_date": page_as_on, **r, **pt.labels, "scraped_utc": ts}
                            for r in pt.progress.to_dict("records")],
                           "as_on_date", page_as_on, ["as_on_date"])
                upsert_csv("national_solar_breakdown",
                           [{"as_on_date": page_as_on, **r, "scraped_utc": ts}
                            for r in pt.solar_breakdown.to_dict("records")],
                           "as_on_date", page_as_on, ["as_on_date"])
                upsert_csv("national_yearwise",
                           [{"as_on_date": page_as_on, **r, "scraped_utc": ts}
                            for r in pt.yearwise.to_dict("records")],
                           "as_on_date", page_as_on, ["as_on_date"])
                loaded.append(f"national tables as on {page_as_on} ({status})")
            else:
                failed_items.append(f"national tables as on {page_as_on}")

        # ---- state-wise PDFs: the one linked on the page, plus any others still in the CMS
        doc_ids = state_doc_ids_from_page(page_json)
        if not doc_ids:
            raise ParseError("Page lists no state-wise PDF document")
        try:
            results, _ = f.get_json(search_url())
            for it in results:
                if it.get("subtype") == "central_documents" and "state wise re" in str(it.get("title", "")).lower():
                    doc_ids.append(int(it["id"]))
        except (FetchError, KeyError, ValueError, TypeError) as e:
            messages.append(f"CMS search for older state PDFs failed ({e}); using page link only")

        parsed_ok = []
        for doc_id in sorted(set(doc_ids), reverse=True):
            doc_json, doc_raw = f.get_json(post_url(doc_id))
            post = doc_json.get("posts") or {}
            acf = post.get("acf_data") or {}
            pdf_info = acf.get("pdf") or {}
            url = pdf_info.get("url")
            if not url:
                raise ParseError(f"CMS document {doc_id} has no PDF URL")
            modified = post.get("post_modified", "")
            if seen(table="state_pdf", doc_id=doc_id, url=url, cms_modified=modified):
                skipped.append(f"state PDF doc {doc_id} (already processed)")
                continue
            pdf = f.get_bytes(url)
            h = sha256(pdf)
            base = {"table": "state_pdf", "doc_id": doc_id, "title": post.get("post_title", ""),
                    "file_date": acf.get("file_date", ""), "cms_modified": modified, "url": url,
                    "sha256": h, "bytes": len(pdf), "run_id": run_id, "recorded_utc": now_utc()}
            if seen(table="state_pdf", sha256=h):
                source_rows.append({**base, "as_on_date": "", "raw_copy": "", "status": "duplicate_file"})
                skipped.append(f"state PDF doc {doc_id} (same file already loaded)")
                continue
            sp = parse_state_pdf(pdf)
            a = sp.as_on.isoformat()
            if sp.repairs:
                messages += sp.repairs
            c = checks.check_state_pdf(sp, nat_cum if a == page_as_on else None)
            all_checks += c
            ok = not any(checks.blocking(x) for x in c)
            fail_dir = None if ok else run_id
            raw_pdf = save_raw(f"pdf/{a}_doc{doc_id}_{h[:8]}.pdf", pdf, fail_dir)
            save_raw(f"cms/{a}_doc{doc_id}_{h[:8]}.json", doc_raw, fail_dir)
            if ok:
                revised = len(sources) and bool(((sources["table"] == "state_pdf") & (sources["as_on_date"] == a)
                                                 & sources["status"].isin({"loaded", "revised"})).any())
                status = "revised" if revised else "loaded"
                parsed_ok.append((sp, doc_id, h))
            else:
                status = "check_failed"
                failed_items.append(f"state PDF as on {a} (doc {doc_id})")
            source_rows.append({**base, "as_on_date": a, "raw_copy": raw_pdf, "status": status})

        lgd = state_lgd_map([sp for sp, _, _ in parsed_ok])
        for sp, doc_id, h in parsed_ok:
            a = sp.as_on.isoformat()
            ts = now_utc()
            rows = []
            for r in sp.rows.to_dict("records"):
                for k, (grp, lvl) in config.STATE_COLUMNS.items():
                    rows.append({"as_on_date": a, "state": r["state"],
                                 "lgd_code": r["lgd_code"] or lgd.get(r["state"], ""),
                                 "technology": k, "technology_group": grp, "level": lvl,
                                 "mw": r[k], "source_doc_id": doc_id, "source_sha256": h[:12],
                                 "scraped_utc": ts})
            upsert_csv("state_cumulative", rows, "as_on_date", a, ["as_on_date"])
            loaded.append(f"state PDF as on {a} (doc {doc_id})")
        if parsed_ok:
            derive_additions()
            # Cross-check: state additions for the page's month should sum to the national month figure
            ad = read_csv("state_monthly_additions")
            if len(ad) and page_as_on:
                m = ad[(ad["as_on_date"] == page_as_on) & (ad["technology"] == "total_re")
                       & (ad["months_covered"] == "1")]
                nat_month = next((r["month_mw"] for r in pt.progress.to_dict("records")
                                  if r["sector"].lower() == "total re"), None)
                if len(m) and nat_month is not None:
                    all_checks.append(checks.share_check(
                        "state_monthly_additions", page_as_on,
                        "State additions sum to national month addition", "Total RE",
                        m["addition_mw"].astype(float).tolist(), nat_month,
                        "breaks if MNRE revises earlier state figures", severity="warning"))

    except Exception as e:  # noqa: BLE001 - report every failure in the run log
        error = f"{type(e).__name__}: {e}"
        traceback.print_exc()

    # ---- records
    append_csv("source_files", source_rows)
    if all_checks:
        append_csv("check_results", [{"run_id": run_id, **r} for r in checks.as_rows(all_checks)])

    n_fail = sum(checks.blocking(c) for c in all_checks)
    n_warn = sum((not c.passed) and c.severity == "warning" for c in all_checks)
    sc = read_csv("state_cumulative")
    latest_state = max(sc["as_on_date"]) if len(sc) else ""
    today = date.fromisoformat(args.today) if args.today else datetime.now(IST).date()
    expected = today.replace(day=1) - timedelta(days=1)
    stale = today.day >= config.STALE_AFTER_DAY and (not latest_state or latest_state < expected.isoformat())

    if error:
        status = "error"
    elif n_fail:
        status = "check_failed"
    elif loaded:
        status = "updated"
    else:
        status = "no_change"
    msg = "; ".join(([error] if error else []) + messages + [f"loaded: {x}" for x in loaded]
                    + [f"FAILED CHECKS: {x}" for x in failed_items] + [f"skipped: {x}" for x in skipped])
    append_csv("run_log", [{
        "run_id": run_id, "started_utc": started, "finished_utc": now_utc(), "trigger": trigger,
        "status": status, "page_as_on": page_as_on, "latest_state_as_on": latest_state,
        "items_loaded": len(loaded), "items_failed": len(failed_items), "items_skipped": len(skipped),
        "checks_run": len(all_checks), "checks_failed": n_fail, "check_warnings": n_warn, "late_release": stale,
        "message": msg[:2000], "run_url": run_url,
    }])

    # ---- summary for the console, GitHub step summary and failure issue
    lines = [f"## MNRE scraper run {run_id}: **{status}**", ""]
    if error:
        lines += [f"**Error:** `{error}`", ""]
    lines += [f"- National tables as on: {page_as_on or 'n/a'}",
              f"- Latest state-wise data held: {latest_state or 'none'}",
              f"- Loaded: {', '.join(loaded) or 'nothing new'}",
              f"- Skipped: {len(skipped)} item(s) already processed"]
    if stale:
        lines.append(f"- **Late release:** no state-wise data as on {expected} yet (after day {config.STALE_AFTER_DAY})")
    if messages:
        lines += ["", "Notes:"] + [f"- {m}" for m in messages]
    if all_checks:
        df = pd.DataFrame(checks.as_rows(all_checks))
        df["failed"] = (~df["passed"]) & (df["severity"] == "error")
        df["warned"] = (~df["passed"]) & (df["severity"] == "warning")
        g = df.groupby(["table", "as_on_date", "check"])[["passed", "failed", "warned"]].sum().reset_index()
        lines += ["", f"### Data checks (pass = parts within ±{config.TOL_PCT}% of the total, "
                      f"or within {config.TOL_ABS_MW} MW)", "",
                  "| Table | As on | Check | Passed | Failed (red) | Warning |", "|---|---|---|---|---|---|"]
        for _, r in g.iterrows():
            lines.append(f"| {r['table']} | {r['as_on_date']} | {r['check']} | {int(r['passed'])} | "
                         f"{int(r['failed'])} | {int(r['warned'])} |")
        bad = df[~df["passed"]]
        if len(bad):
            lines += ["", "### Checks not passed", "",
                      "| Severity | Table | As on | Check | Subject | Parts sum | Total | % of total |",
                      "|---|---|---|---|---|---|---|---|"]
            for _, r in bad.head(60).iterrows():
                lines.append(f"| {r['severity']} | {r['table']} | {r['as_on_date']} | {r['check']} | {r['subject']} | "
                             f"{r['parts_sum']} | {r['reported_total']} | {r['pct_of_total']} |")
    if run_url:
        lines += ["", f"Run log: {run_url}"]
    summary = "\n".join(lines)
    print(summary)
    (config.ROOT / "run_summary.md").write_text(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(summary + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"status={status}\nnew_data={'true' if loaded else 'false'}\n"
                     f"late={'true' if stale else 'false'}\nexpected_as_on={expected}\n")
    return 1 if status in ("error", "check_failed") else 0


if __name__ == "__main__":
    sys.exit(main())
