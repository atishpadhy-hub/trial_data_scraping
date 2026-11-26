"""Settings for the MNRE Physical Achievements scraper."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = ROOT / "raw"

SITE = "https://mnre.gov.in"
CMS = f"{SITE}/cms/wp-json"
PAGE_URL = f"{SITE}/documents/guidelines/physical-achievements-kzN2kTMtQWa?pageTitle=Physical-Achievements"
PAGE_SLUG = "physical-achievements"
PAGE_ID_FALLBACK = 19679  # CMS post ID of the Physical Achievements page (Nov 2026)
STATE_DOC_SEARCH = "State wise RE Installed Capacity"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 (CEEW research data collection)"
)

# Data check tolerance: a share sum passes if it is within +/- TOL_PCT of 100 %,
# or the absolute gap is at most TOL_ABS_MW (covers rounding on very small numbers).
TOL_PCT = 0.5
TOL_ABS_MW = 0.05

# Day of month (IST) after which a missing previous-month release is reported as late.
STALE_AFTER_DAY = 20

# Output tables (one growing CSV per table)
CSV = {
    "national_progress": DATA / "national_progress.csv",
    "national_solar_breakdown": DATA / "national_solar_breakdown.csv",
    "national_yearwise": DATA / "national_yearwise.csv",
    "state_cumulative": DATA / "state_cumulative.csv",
    "state_monthly_additions": DATA / "state_monthly_additions.csv",
    "source_files": DATA / "source_files.csv",
    "check_results": DATA / "check_results.csv",
    "run_log": DATA / "run_log.csv",
}

# State-wise PDF columns: key -> (technology group, level)
STATE_COLUMNS = {
    "solar_ground_mounted": ("Solar", "component"),
    "solar_rooftop": ("Solar", "component"),
    "solar_hybrid": ("Solar", "component"),
    "solar_offgrid_kusum_b": ("Solar", "component"),
    "solar_total": ("Solar", "subtotal"),
    "wind": ("Wind", "technology"),
    "bio_bagasse_cogen": ("Bio-power", "component"),
    "bio_non_bagasse_cogen": ("Bio-power", "component"),
    "bio_wte": ("Bio-power", "component"),
    "bio_wte_offgrid": ("Bio-power", "component"),
    "bio_total": ("Bio-power", "subtotal"),
    "small_hydro": ("Small hydro", "technology"),
    "large_hydro": ("Large hydro", "technology"),
    "total_re": ("Total RE", "total"),
}
SOLAR_PARTS = ["solar_ground_mounted", "solar_rooftop", "solar_hybrid", "solar_offgrid_kusum_b"]
BIO_PARTS = ["bio_bagasse_cogen", "bio_non_bagasse_cogen", "bio_wte", "bio_wte_offgrid"]
RE_TECHNOLOGIES = ["solar_total", "wind", "bio_total", "small_hydro", "large_hydro"]
