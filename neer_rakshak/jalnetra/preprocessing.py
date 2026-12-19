"""Chronological cleaning. Raw readings are preserved; anomalies are NOT removed."""
import numpy as np
import pandas as pd
from . import config as C


def preprocess(raw: pd.DataFrame):
    """Returns (clean, report). `clean` keeps every raw row (sorted, de-duplicated) and adds:
    depth_bgl (=-raw, m below ground), valid (physically plausible), qc_reason."""
    rep = {"rows_in": len(raw), "missing_values": int(raw["raw"].isna().sum()),
           "bad_timestamps": int(raw["ts"].isna().sum())}
    df = raw.dropna(subset=["ts"]).copy()
    rep["duplicate_station_ts"] = int(df.duplicated(["station", "ts"]).sum())
    df = df.sort_values(["station", "ts"]).drop_duplicates(["station", "ts"], keep="first").reset_index(drop=True)
    df["depth_bgl"] = -df["raw"]
    sentinel = df["raw"].isin(C.SENTINEL_RAW)
    out_range = (df["depth_bgl"] < C.VALID_DEPTH_MIN) | (df["depth_bgl"] > C.VALID_DEPTH_MAX)
    df["qc_reason"] = np.select([df["raw"].isna(), sentinel, out_range], ["missing", "sentinel", "out_of_range"], "ok")
    df["valid"] = df["qc_reason"].eq("ok")
    rep.update(sentinel=int(sentinel.sum()), out_of_range=int((out_range & ~sentinel).sum()),
               valid_rows=int(df["valid"].sum()), rows_out=len(df))
    return df, rep


def split_masks(ts: pd.Series):
    return (ts < pd.Timestamp(C.TRAIN_END),
            (ts >= pd.Timestamp(C.TRAIN_END)) & (ts < pd.Timestamp(C.VAL_END)),
            ts >= pd.Timestamp(C.VAL_END))


def station_thresholds(depth: pd.Series, min_spread=1.0):
    """Station-specific, data-driven defaults (NOT official limits):
    critical-low  = 95th percentile of the station's TRAIN-period depth (deepest 5 % of its own history)
    high-water    = 5th percentile (shallowest 5 %).  If the station barely moves (spread < min_spread m)
    thresholds are disabled (None) rather than inventing meaningless limits."""
    d = depth.dropna()
    if len(d) < 50:
        return {"critical": None, "high": None}
    p05, med, p95 = np.percentile(d, [5, 50, 95])
    crit = float(p95) if p95 - med >= min_spread / 2 else None
    high = float(p05) if med - p05 >= min_spread / 2 else None
    return {"critical": crit, "high": high}
