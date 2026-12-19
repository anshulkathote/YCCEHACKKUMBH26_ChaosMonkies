"""Load raw DWLR CSVs (raw values are never modified here)."""
import io
import pandas as pd
from .config import DEFAULT_CSV

VALUE_COL_CANDIDATES = ["Groundwater Level Telemetry 6 Hourly (meter)", "gwl", "value", "reading", "water_level"]
TIME_COL_CANDIDATES = ["Data Acquisition Time", "ts", "timestamp", "time", "datetime", "date"]
STATION_COL_CANDIDATES = ["Station", "station", "Station Name", "station_id"]


def _first(cols, cands):
    low = {c.lower(): c for c in cols}
    for c in cands:
        if c.lower() in low:
            return low[c.lower()]
    return None


def load_raw(src=DEFAULT_CSV) -> pd.DataFrame:
    """Return a tidy frame with columns station, ts, raw (+ lat/lon/RL/tehsil when present).
    `raw` is exactly what the sensor sent. Works for the CGWB/India-WRIS export and for simple
    uploaded files that have a station (optional), timestamp and value column."""
    if hasattr(src, "read"):
        df = pd.read_csv(src)
    else:
        df = pd.read_csv(src)
    vcol, tcol = _first(df.columns, VALUE_COL_CANDIDATES), _first(df.columns, TIME_COL_CANDIDATES)
    scol = _first(df.columns, STATION_COL_CANDIDATES)
    if vcol is None or tcol is None:
        raise ValueError(f"Could not find a value/timestamp column in {list(df.columns)}")
    out = pd.DataFrame({
        "station": df[scol].astype(str) if scol else "UPLOADED",
        "ts": pd.to_datetime(df[tcol], format="%d-%m-%Y %H:%M", errors="coerce"),
        "raw": pd.to_numeric(df[vcol], errors="coerce"),
    })
    if out["ts"].isna().mean() > 0.5:   # different date format
        out["ts"] = pd.to_datetime(df[tcol], errors="coerce", dayfirst=True)
    for src_c, dst in [("Latitude", "lat"), ("Longitude", "lon"), ("RL_MSL", "rl_msl"), ("Tehsil", "tehsil")]:
        if src_c in df.columns:
            out[dst] = df[src_c]
    return out


def parse_manual(text: str, start="2025-01-01 00:00", step_h=6) -> pd.DataFrame:
    """Manual entry: comma / space / newline separated depth values (positive = m bgl)
    -> stored as raw = -depth, so manual input follows the same convention as the CSV."""
    vals = [float(v) for v in text.replace(",", " ").split()]
    ts = pd.date_range(start, periods=len(vals), freq=f"{step_h}h")
    return pd.DataFrame({"station": "MANUAL", "ts": ts, "raw": [-v for v in vals]})
