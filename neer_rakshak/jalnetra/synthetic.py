"""Controlled fault-injection scenarios. Original data are never modified: every scenario works on a COPY and
all synthetic points are tagged. Results from these tests do NOT represent real-world field performance."""
import numpy as np
import pandas as pd
from .classifier import StationEngine

KINDS = ["spike", "drop", "drift", "flatline", "missing", "depletion", "high"]
EXPECT = {"spike": {"sensor_spike"}, "drop": {"sensor_drop"}, "drift": {"sensor_drift"}, "flatline": {"sensor_flatline"},
          "missing": {"data_gap"}, "depletion": {"depletion_warning", "critical_low"}, "high": {"high_groundwater"}}
CRISIS = {"depletion_warning", "critical_low", "high_groundwater"}
POS = 60


def pick_segments(valid_test: pd.DataFrame, n, length=160, seed=42, min_depth=5.0):
    """Random contiguous real segments (no gaps > 9 h, all valid) from the TEST period."""
    rng = np.random.RandomState(seed)
    segs, tries = [], 0
    stations = valid_test["station"].unique()
    while len(segs) < n and tries < 5000:
        tries += 1
        s = stations[rng.randint(len(stations))]
        g = valid_test[valid_test.station == s].reset_index(drop=True)
        if len(g) < length + 5:
            continue
        i = rng.randint(0, len(g) - length)
        seg = g.iloc[i:i + length]
        gaps = seg["ts"].diff().dt.total_seconds().div(3600).iloc[1:]
        if gaps.max() <= 9 and seg["depth_bgl"].iloc[POS - 8:POS].min() >= min_depth and seg["raw"].nunique() > 20:
            segs.append((s, seg[["ts", "raw", "depth_bgl"]].reset_index(drop=True)))
    return segs


def inject(kind, seg: pd.DataFrame, rng):
    """Returns (modified copy with columns ts, raw, synthetic[bool], thresholds override or None)."""
    s = seg.copy(); s["synthetic"] = False
    d = s["depth_bgl"].to_numpy().copy()
    thr = None
    if kind == "spike":
        d[POS] += rng.uniform(3, 10); s.loc[POS, "synthetic"] = True
    elif kind == "drop":
        d[POS] = max(0.2, d[POS] - rng.uniform(3, 10)); s.loc[POS, "synthetic"] = True
    elif kind == "drift":
        n = len(d) - POS; d[POS:] += 0.03 * np.arange(1, n + 1); s.loc[POS:, "synthetic"] = True
    elif kind == "flatline":
        d[POS:POS + 16] = d[POS - 1]; s.loc[POS:POS + 15, "synthetic"] = True
    elif kind == "missing":
        s.loc[POS:POS + 5, "synthetic"] = True
        s = s.drop(index=range(POS, POS + 6)).reset_index(drop=True)
        d = s["depth_bgl"].to_numpy().copy()
    elif kind == "depletion":
        j = np.arange(1, len(d) - POS + 1); d[POS:] += np.minimum(0.35 * j, 4.2); s.loc[POS:, "synthetic"] = True
        thr = {"critical": float(d[POS - 1] + 3.0), "high": None}
    elif kind == "high":
        j = np.arange(1, len(d) - POS + 1); d[POS:] = np.maximum(0.1, d[POS:] - np.minimum(0.4 * j, 4.0)); s.loc[POS:, "synthetic"] = True
        thr = {"critical": None, "high": float(seg["depth_bgl"].iloc[POS - 1] - 3.0)}
    if kind != "flatline":
        s["raw"] = -np.round(d, 3)
    else:
        s["raw"] = -d
    s["depth_bgl"] = d
    return s, thr


def run_engine(models, station, df, thresholds=None, peer_rate=0.0, cfg=None):
    e = StationEngine(station, models, cfg, thresholds=thresholds)
    alerts = []
    for ts, raw in zip(df["ts"], df["raw"]):
        r = e.step(ts, raw, peer_rate)
        alerts += r["alerts"]
    return alerts


def naive_crisis(df, thresholds, jump=1.0):
    """No-QC baseline: a single reading beyond a threshold, or a >1 m jump, is a groundwater crisis."""
    d = df["depth_bgl"].to_numpy()
    hit = np.abs(np.diff(d, prepend=d[0])) > jump
    if thresholds.get("critical") is not None: hit |= d >= thresholds["critical"]
    if thresholds.get("high") is not None: hit |= d <= thresholds["high"]
    return bool(hit[POS:].any())


def run_suite(models, valid_test, n_trials=15, seed=42):
    rows = []
    for t, (station, seg) in enumerate(pick_segments(valid_test, n_trials, seed=seed)):
        rng = np.random.RandomState(seed + t)
        st_thr = models.station_stats(station).get("thresholds", {})
        base = {(a["kind"], a["ts"]) for a in run_engine(models, station, seg, st_thr)}
        for kind in KINDS:
            s, thr = inject(kind, seg, rng)
            use_thr = thr if thr is not None else st_thr
            alerts = [a for a in run_engine(models, station, s, use_thr) if (a["kind"], a["ts"]) not in base and a["ts"] >= seg["ts"].iloc[POS]]
            kinds = {a["kind"] for a in alerts}
            crisis_kinds = {a['kind'] for a in alerts if a['kind'] in CRISIS and not a.get('drift_suspected')}
            exp = EXPECT[kind]
            correct = exp <= kinds if kind == "depletion" else bool(exp & kinds)
            if kind == "depletion":
                correct = "depletion_warning" in kinds and "critical_low" in kinds
            rows.append(dict(trial=t, station=station, scenario=kind, detected_correctly=correct,
                             false_crisis=(kind in ("spike", "drop", "drift", "flatline", "missing") and bool(crisis_kinds)),
                             alerts=sorted(kinds),
                             naive_false_crisis=(kind in ("spike", "drop") and naive_crisis(s, use_thr))))
    return pd.DataFrame(rows)


def canonical_scenarios(models):
    """The four scenarios from the brief (m bgl). Embedded after a 20-reading quiet preamble and, for the two
    genuine-change cases, extended with readings that hold the new level for persist_k=3 readings."""
    pre = 12.0 + np.random.RandomState(1).normal(0, 0.06, 20)
    cases = {
        "1. Isolated spike": ([12.0, 12.2, 12.1, 12.3, 25.0, 12.2, 12.1, 12.3], "Sensor spike fault"),
        "2. Genuine depletion": ([12.0, 12.4, 12.8, 13.5, 14.2, 15.0, 16.0, 16.2, 16.3], "Depletion warning -> Critical low"),
        "3. Isolated drop": ([12.0, 12.1, 12.2, 4.0, 12.2, 12.1], "Sensor drop fault"),
        "4. Genuine high groundwater": ([12.0, 11.5, 10.8, 9.5, 8.0, 7.9, 7.8], "High-groundwater alert"),
    }
    out = []
    for name, (seq, expected) in cases.items():
        e = StationEngine("TEST", models, thresholds={"critical": 15.5, "high": 9.0},
                          stats=dict(models.default, med=12.0, sigma_res=0.15, diff_scale=0.1, iqr=2.0))
        ts0, kinds = pd.Timestamp("2025-03-01"), []
        for i, v in enumerate(list(pre) + list(seq)):
            kinds += [a["kind"] for a in e.step(ts0 + pd.Timedelta(hours=6 * i), -v)["alerts"]]
        out.append(dict(Scenario=name, Sequence=", ".join(str(x) for x in seq), Expected=expected, System_output=", ".join(kinds) or "none"))
    return pd.DataFrame(out)
