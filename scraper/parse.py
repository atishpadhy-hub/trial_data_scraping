"""Parsers for the Physical Achievements page (CMS JSON) and the state-wise PDF."""
import io
import re
from dataclasses import dataclass, field
from datetime import date

import pandas as pd
import pdfplumber

from . import config


class ParseError(RuntimeError):
    pass


NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
AS_ON_RE = re.compile(r"as\s+on\s*\(?\s*(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4})", re.I)
TILL_RE = re.compile(r"till\s*-?\s*(\d{1,2})\.(\d{1,2})\.(\d{4})", re.I)


def clean(s) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def to_float(s):
    """'1,234.50' -> 1234.5; blank -> None."""
    s = clean(s).replace(",", "")
    if s in ("", "-", "--", "nan", "NaN", "None"):
        return None
    m = NUM_RE.fullmatch(s)
    if not m:
        raise ParseError(f"Not a number: {s!r}")
    return float(s)


def parse_as_on(text: str, pattern=AS_ON_RE) -> date:
    m = pattern.search(text or "")
    if not m:
        raise ParseError(f"No 'as on' date found in: {clean(text)[:160]!r}")
    d, mth, y = map(int, m.groups())
    return date(y, mth, d)


# --------------------------------------------------------------------------- page

@dataclass
class PageTables:
    as_on: date
    progress: pd.DataFrame           # sector x (month, fy_to_date, cumulative)
    solar_breakdown: pd.DataFrame    # component x gw
    yearwise: pd.DataFrame           # sector x period (long)
    labels: dict = field(default_factory=dict)
    html_for_hash: str = ""


def _blocks(page_json) -> list:
    try:
        return page_json["posts"]["acf_data"]["file"]
    except (KeyError, TypeError):
        raise ParseError("CMS page JSON has no posts.acf_data.file list (site structure changed?)")


def state_doc_ids_from_page(page_json) -> list[int]:
    ids = []
    for b in _blocks(page_json):
        if (b.get("type") or "").upper() == "PDF" and isinstance(b.get("file"), list):
            ids += [int(x) for x in b["file"] if str(x).isdigit() and int(x) > 0]
    return ids


def parse_page(page_json) -> PageTables:
    blocks = _blocks(page_json)
    progress_html = next((b.get("content") or "" for b in blocks
                          if "Cumulative Physical Progress" in (b.get("content") or "")), "")
    yearwise_html = next((b.get("content") or "" for b in blocks
                          if "Year wise Achievements" in (b.get("content") or "")), "")
    if not progress_html:
        raise ParseError("National progress block ('Cumulative Physical Progress') not found")
    if not yearwise_html:
        raise ParseError("Year-wise block ('Year wise Achievements') not found")

    # National progress table
    t = pd.read_html(io.StringIO(progress_html))[0]
    t.columns = [clean(c) for c in t.columns]
    if len(t.columns) != 4:
        raise ParseError(f"National progress table has {len(t.columns)} columns, expected 4: {list(t.columns)}")
    as_on = parse_as_on(t.columns[3])
    rows = []
    for _, r in t.iterrows():
        sector = clean(r.iloc[0])
        vals = [to_float(v) for v in r.iloc[1:4]]
        if not sector or all(v is None for v in vals):
            continue  # section heading such as 'Installed RE Capacity (Capacities in MW)'
        rows.append({"sector": sector.rstrip("*^# ").strip(),
                     "month_mw": vals[0], "fy_to_date_mw": vals[1], "cumulative_mw": vals[2]})
    progress = pd.DataFrame(rows)
    labels = {"month_label": t.columns[1], "fy_label": t.columns[2]}

    # Solar breakdown lines (GW) under the progress table
    text = clean(re.sub(r"<[^>]+>", " ", progress_html))
    sb = []
    for label, pat in [
        ("Solar Power (cumulative)", r"Solar Power\*?\s*\(Cumulative\)\s*:\s*([\d.,]+)\s*GW"),
        ("Ground Mounted Solar Plant", r"Ground Mounted Solar Plant\s*:\s*([\d.,]+)\s*GW"),
        ("Grid Connected Solar Rooftop", r"Grid Connected Solar Rooftop\s*:\s*([\d.,]+)\s*GW"),
        ("Hybrid Projects (Solar Component)", r"Hybrid Projects\s*\(Solar Component\)\s*:\s*([\d.,]+)\s*GW"),
        ("Off-Grid Solar", r"Off-Grid Solar\s*:\s*([\d.,]+)\s*GW"),
    ]:
        m = re.search(pat, text, re.I)
        sb.append({"component": label, "gw": to_float(m.group(1)) if m else None})
    solar = pd.DataFrame(sb)

    # Year-wise table
    y = pd.read_html(io.StringIO(yearwise_html))[0]
    y.columns = [clean(c) for c in y.columns]
    yrows = []
    for _, r in y.iterrows():
        sector = clean(r.iloc[0])
        if not sector:
            continue
        for col in y.columns[1:]:
            yrows.append({"sector": sector, "period": col, "mw": to_float(r[col])})
    yearwise = pd.DataFrame(yrows)
    yw_as_on = parse_as_on(y.columns[-1], TILL_RE)
    if yw_as_on != as_on:
        raise ParseError(f"Year-wise table is as on {yw_as_on}, progress table as on {as_on}")

    return PageTables(as_on, progress, solar, yearwise, labels, progress_html + yearwise_html)


# --------------------------------------------------------------------------- state PDF

_HEADER_RULES = [  # (substring in combined header, key); first match wins
    ("s. no", "s_no"), ("s.no", "s_no"),
    ("lgd", "lgd_code"),
    ("states", "state"),
    ("ground mounted", "solar_ground_mounted"),
    ("rts", "solar_rooftop"),
    ("hybrid", "solar_hybrid"),
    ("kusum", "solar_offgrid_kusum_b"),
    ("solar power total", "solar_total"),
    ("wind", "wind"),
    ("non- bagasse", "bio_non_bagasse_cogen"), ("non-bagasse", "bio_non_bagasse_cogen"),
    ("non bagasse", "bio_non_bagasse_cogen"),
    ("bagasse", "bio_bagasse_cogen"),
    ("waste to energy (off-grid)", "bio_wte_offgrid"),
    ("waste to energy", "bio_wte"),
    ("bio power total", "bio_total"),
    ("small hydro", "small_hydro"),
    ("large hydro", "large_hydro"),
    ("total", "total_re"),
]


def _map_headers(grid, h):
    """Combine the group header row and the sub-header row, then map to keys."""
    top, sub = grid[h], grid[h + 1]
    ncol = len(top)
    keys, group = [], ""
    for i in range(ncol):
        if top[i] is not None and clean(top[i]):
            group = clean(top[i])
        elif top[i] is not None:
            group = ""
        label = clean(f"{group} {sub[i] or ''}").lower()
        key = next((k for s, k in _HEADER_RULES if s in label), None)
        keys.append((key, label))
    found = [k for k, _ in keys if k]
    dupes = {k for k in found if found.count(k) > 1}
    if dupes:
        raise ParseError(f"Ambiguous PDF headers {sorted(dupes)}: {[l for _, l in keys]}")
    needed = {"state", *config.STATE_COLUMNS}
    missing = needed - set(found)
    if missing:
        raise ParseError(f"PDF headers missing {sorted(missing)}; headers seen: {[l for _, l in keys]}")
    unknown = [l for k, l in keys if not k and l]
    if unknown:
        raise ParseError(f"Unrecognised PDF header(s) {unknown}; layout changed?")
    return [k for k, _ in keys]


def canonical_state(name: str) -> str:
    n = clean(name).replace(" ,", ",")
    n = re.sub(r"\s*&\s*", " & ", n)
    fixes = {"andaman & nicobar islands": "Andaman & Nicobar Islands",
             "dadra & nagar haveli and daman & diu": "Dadra & Nagar Haveli and Daman & Diu",
             "jammu & kashmir": "Jammu & Kashmir"}
    return fixes.get(n.lower(), n)


@dataclass
class StatePdf:
    as_on: date
    title: str
    rows: pd.DataFrame       # one row per state (+ 'Others'), wide, keys from STATE_COLUMNS
    total_row: dict          # the PDF's 'Total (MW)' row
    has_lgd: bool
    repairs: list


def parse_state_pdf(pdf_bytes: bytes) -> StatePdf:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        if len(pdf.pages) != 1:
            raise ParseError(f"State PDF has {len(pdf.pages)} pages, expected 1")
        page = pdf.pages[0]
        text = page.extract_text() or ""
        tables = page.extract_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"})
    if not text.strip():
        raise ParseError("State PDF has no text layer (scanned image?)")
    as_on = parse_as_on(text)
    title = next((clean(l) for l in text.splitlines() if AS_ON_RE.search(l)), "")
    if not tables:
        raise ParseError("No ruled table found in state PDF")
    grid = max(tables, key=len)
    h = next((i for i, r in enumerate(grid) if r and clean(r[0]).lower().startswith("s. no")), None)
    if h is None:
        raise ParseError("Header row starting 'S. No.' not found in state PDF table")
    keys = _map_headers(grid, h)
    start = h + 2
    if start < len(grid) and all(clean(c) in ("", "(MW)") for c in grid[start]):
        start += 1  # units row

    rows, total, repairs = [], None, []
    for r in grid[start:]:
        rec = {k: r[i] for i, k in enumerate(keys) if k}
        state = clean(rec.get("state"))
        if not state:
            continue
        # Repair text that overflowed from the state cell into the next cell,
        # e.g. 'Andaman & Nicobar I' | 'slands25.05'
        for k in config.STATE_COLUMNS:
            v = clean(rec.get(k))
            m = re.match(r"^([A-Za-z][A-Za-z &().-]*?)\s*(-?\d[\d,]*(?:\.\d+)?)$", v)
            if m:
                state = state + m.group(1)
                rec[k] = m.group(2)
                repairs.append(f"{state}: moved '{m.group(1)}' from {k} into state name")
        vals = {k: to_float(rec.get(k)) for k in config.STATE_COLUMNS}
        if state.lower().startswith("total"):
            total = vals
            break
        row = {"s_no": clean(rec.get("s_no")), "state": canonical_state(state),
               "lgd_code": clean(rec.get("lgd_code")) if "lgd_code" in keys else ""}
        row.update({k: (v if v is not None else 0.0) for k, v in vals.items()})
        rows.append(row)
    if total is None:
        raise ParseError("'Total (MW)' row not found in state PDF")
    total = {k: (v if v is not None else 0.0) for k, v in total.items()}
    df = pd.DataFrame(rows)
    if len(df) < 30:
        raise ParseError(f"Only {len(df)} state rows parsed; expected about 37")
    return StatePdf(as_on, title, df, total, "lgd_code" in keys, repairs)
