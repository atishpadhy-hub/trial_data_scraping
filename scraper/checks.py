"""Data checks. Every check compares a sum of parts with a reported total and
expresses it as a percentage: it passes when the parts add up to 100 % within
config.TOL_PCT (or within config.TOL_ABS_MW for very small numbers)."""
from dataclasses import dataclass, asdict

from . import config


@dataclass
class Check:
    table: str
    as_on_date: str
    check: str
    subject: str
    parts_sum: float
    reported_total: float
    pct_of_total: float | None
    passed: bool
    note: str = ""
    severity: str = "error"   # "error" turns the run red; "warning" is reported only


def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if x != x else x  # NaN -> 0


def share_check(table, as_on, check, subject, parts, total, note="", severity="error") -> Check:
    parts_sum = round(sum(_num(p) for p in parts), 4)
    total = round(_num(total), 4)
    gap = abs(parts_sum - total)
    pct = round(100.0 * parts_sum / total, 3) if total else (100.0 if parts_sum == 0 else None)
    passed = gap <= config.TOL_ABS_MW or (pct is not None and abs(pct - 100.0) <= config.TOL_PCT)
    return Check(table, str(as_on), check, subject, parts_sum, total, pct, passed, note, severity)


def check_state_pdf(sp, national_cumulative: dict | None = None) -> list[Check]:
    out = []
    t = "state_cumulative"
    rows = sp.rows.to_dict("records") + [{"state": "Total (MW) row", **sp.total_row}]
    for r in rows:
        s = r["state"]
        out.append(share_check(t, sp.as_on, "RE technologies sum to Total RE", s,
                               [r[k] for k in config.RE_TECHNOLOGIES], r["total_re"],
                               "solar + wind + bio-power + small hydro + large hydro"))
        out.append(share_check(t, sp.as_on, "Solar components sum to Solar total", s,
                               [r[k] for k in config.SOLAR_PARTS], r["solar_total"]))
        out.append(share_check(t, sp.as_on, "Bio-power components sum to Bio-power total", s,
                               [r[k] for k in config.BIO_PARTS], r["bio_total"]))
    for k in config.STATE_COLUMNS:
        out.append(share_check(t, sp.as_on, "States sum to PDF Total row", k,
                               sp.rows[k].tolist(), sp.total_row[k]))
    if national_cumulative:
        for k, v in national_cumulative.items():
            out.append(share_check(t, sp.as_on, "PDF Total row matches national table", k,
                                   [sp.total_row[k]], v))
    return out


# National progress table sector names as published on the page
NAT_TECH = ["Solar Power", "Wind Power", "Biomass (Bagasse) Cogeneration",
            "Biomass(non-bagasse)Cogeneration", "Waste to Energy",
            "Waste to Energy (off-grid)", "Small Hydro Power"]
NAT_TO_STATE_KEY = {
    "Solar Power": "solar_total", "Wind Power": "wind",
    "Biomass (Bagasse) Cogeneration": "bio_bagasse_cogen",
    "Biomass(non-bagasse)Cogeneration": "bio_non_bagasse_cogen",
    "Waste to Energy": "bio_wte", "Waste to Energy (off-grid)": "bio_wte_offgrid",
    "Small Hydro Power": "small_hydro", "Large Hydro": "large_hydro", "Total RE": "total_re",
}


def _norm(s):
    return s.lower().replace(" ", "")


def check_page(pt) -> list[Check]:
    out = []
    t = "national_progress"
    p = {_norm(r["sector"]): r for r in pt.progress.to_dict("records")}

    def get(name):
        r = p.get(_norm(name))
        if r is None:
            raise KeyError(f"National progress table has no row '{name}'")
        return r

    for col, label in [("month_mw", "month"), ("fy_to_date_mw", "FY to date"),
                       ("cumulative_mw", "cumulative")]:
        out.append(share_check(t, pt.as_on, f"RE technologies sum to Sub Total ({label})", "All India",
                               [get(n)[col] for n in NAT_TECH], get("Sub Total (Exc. Large Hydro)")[col]))
        out.append(share_check(t, pt.as_on, f"Sub Total + Large Hydro = Total RE ({label})", "All India",
                               [get("Sub Total (Exc. Large Hydro)")[col], get("Large Hydro")[col]],
                               get("Total RE")[col]))
        out.append(share_check(t, pt.as_on, f"Total RE + Nuclear = Total Non-Fossil ({label})", "All India",
                               [get("Total RE")[col], get("Nuclear Power")[col]],
                               get("Total Non-Fossil")[col]))

    sb = {r["component"]: r["gw"] for r in pt.solar_breakdown.to_dict("records")}
    out.append(share_check("national_solar_breakdown", pt.as_on, "Solar components sum to Solar (GW)",
                           "All India", [v for k, v in sb.items() if k != "Solar Power (cumulative)"],
                           sb.get("Solar Power (cumulative)"), "published in GW to 2 d.p."))

    y = pt.yearwise
    periods = list(dict.fromkeys(y["period"]))
    secs = [s for s in dict.fromkeys(y["sector"]) if s.lower() != "total"]
    for per in periods:
        sub = y[y["period"] == per]
        out.append(share_check("national_yearwise", pt.as_on, "RE technologies sum to Total", per,
                               sub[sub["sector"].isin(secs)]["mw"].tolist(),
                               sub[sub["sector"].str.lower() == "total"]["mw"].sum()))
    for s in dict.fromkeys(y["sector"]):
        sub = y[y["sector"] == s]
        out.append(share_check("national_yearwise", pt.as_on, "Years sum to cumulative", s,
                               sub[sub["period"].isin(periods[:-1])]["mw"].tolist(),
                               sub[sub["period"] == periods[-1]]["mw"].sum(),
                               "consistency of MNRE's historical series", severity="warning"))
    return out


def national_cumulative_by_state_key(pt) -> dict:
    out = {}
    for r in pt.progress.to_dict("records"):
        for name, key in NAT_TO_STATE_KEY.items():
            if _norm(r["sector"]) == _norm(name):
                out[key] = r["cumulative_mw"]
    return out


def blocking(c: Check) -> bool:
    return not c.passed and c.severity == "error"


def as_rows(checks):
    return [asdict(c) for c in checks]
