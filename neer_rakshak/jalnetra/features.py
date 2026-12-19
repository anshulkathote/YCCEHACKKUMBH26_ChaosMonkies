"""Feature engineering shared VERBATIM by batch training and the live engine (no train/serve skew).
Window matrix W has shape (n, N_HIST): columns oldest -> newest, so W[:, -1] is the previous trusted reading."""
import numpy as np
import pandas as pd
from .config import N_HIST, MAX_SPAN_H

_X = np.arange(N_HIST) - (N_HIST - 1) / 2.0
XGB_FEATURES = ["d1", "d2", "d3", "d4", "net8", "m4", "m8", "s4", "s8", "slope8",
                "hour", "doy_sin", "doy_cos", "dt_h", "lvl", "st_med"]
IF_FEATURES = ["d1", "dev_med", "d2", "log_sd", "lvl_z", "net_z"]


def xgb_features(W, dt_h, ts, st_med):
    """W (n,8) causal window; dt_h hours since newest window reading; ts DatetimeIndex/Series of target time."""
    ts = pd.DatetimeIndex(ts)
    L1 = W[:, -1]
    doy = ts.dayofyear.values / 365.25 * 2 * np.pi
    X = np.column_stack([
        W[:, -1] - W[:, -2], W[:, -2] - W[:, -3], W[:, -3] - W[:, -4], W[:, -4] - W[:, -5],
        L1 - W[:, 0], W[:, -4:].mean(1) - L1, W.mean(1) - L1, W[:, -4:].std(1), W.std(1),
        (W * _X).sum(1) / (_X ** 2).sum(),
        ts.hour.values, np.sin(doy), np.cos(doy), dt_h, L1, np.broadcast_to(st_med, L1.shape)])
    return X.astype(np.float32)


def if_features(depth, W, diff_scale, st_med, st_iqr):
    """Isolation-Forest features, scaled per station so pooled training is comparable across stations."""
    s = np.maximum(diff_scale, 0.02)
    last, prev = W[:, -1], W[:, -2]
    X = np.column_stack([
        (depth - last) / s,
        (depth - np.median(W, axis=1)) / s,
        ((depth - last) - (last - prev)) / s,
        np.log1p(W.std(1) / s),
        (depth - st_med) / np.maximum(st_iqr, 0.5),
        (depth - W[:, 0]) / s])
    return np.clip(X, -500, 500).astype(np.float32)


def build_windows(df: pd.DataFrame):
    """Batch builder on a frame with columns station, ts, depth_bgl (valid rows only, sorted).
    Returns frame with W0..W7, dt_h, span_h, ok."""
    g = df.groupby("station", sort=False)
    cols = {}
    for k in range(1, N_HIST + 1):
        cols[f"L{k}"] = g["depth_bgl"].shift(k)
    ts_l1 = g["ts"].shift(1)
    ts_l8 = g["ts"].shift(N_HIST)
    out = df.copy()
    for k in range(1, N_HIST + 1):
        out[f"L{k}"] = cols[f"L{k}"]
    out["dt_h"] = (out["ts"] - ts_l1).dt.total_seconds() / 3600
    out["span_h"] = (out["ts"] - ts_l8).dt.total_seconds() / 3600
    out["ok"] = out[[f"L{k}" for k in range(1, N_HIST + 1)]].notna().all(axis=1) & (out["span_h"] <= MAX_SPAN_H)
    return out


def window_matrix(frame: pd.DataFrame):
    return frame[[f"L{k}" for k in range(N_HIST, 0, -1)]].to_numpy(dtype=np.float64)
