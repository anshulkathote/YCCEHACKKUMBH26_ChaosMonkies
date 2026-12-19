"""Model comparison and system evaluation (point-level + event-level) on the held-out TEST period."""
import json, time
import numpy as np, pandas as pd, joblib
from . import config as C
from .classifier import Models
from .config import EngineConfig
from .features import build_windows
from .preprocessing import split_masks
from .train_xgb import make_xgb_frame
from .train_iforest import make_if_matrix
from .features import xgb_features, if_features, window_matrix
from .simulation import Simulator, peer_rates
from . import synthetic as S


def point_level(models: Models, valid, n_per_station=40, seed=42):
    """Inject single-reading anomalies into the *target* point of held-out test rows (causal window stays clean).
    Reports recall by magnitude, false-positive rate on untouched points, and runtime."""
    cfg = EngineConfig()
    fr = build_windows(valid)
    _, _, te = split_masks(valid["ts"])
    f = fr[te & fr["ok"]].reset_index(drop=True)
    rng = np.random.RandomState(seed)
    W = window_matrix(f)
    st = lambda k: f["station"].map(lambda s: models.station_stats(s)[k]).to_numpy()
    sig = np.maximum(st("sigma_res"), 0.03)
    dt = f["dt_h"].to_numpy()
    X = xgb_features(W, dt, f["ts"], st("med"))
    t0 = time.perf_counter(); delta = models.booster.inplace_predict(X); t_x = (time.perf_counter() - t0) / len(f)
    exp = W[:, -1] + delta

    def score(depth):
        z = (depth - exp) / sig
        Xi = if_features(depth, W, st("diff_scale"), st("med"), st("iqr"))
        t0 = time.perf_counter(); sc = models.iso.decision_function(Xi); t_i = (time.perf_counter() - t0) / len(f)
        flag = sc < models.if_thr
        return z, flag, sc, t_i

    z0, fl0, sc0, t_if = score(f["depth_bgl"].to_numpy())
    methods = lambda z, fl: {
        "XGBoost residual rule (|z|>=z_hi)": np.abs(z) >= cfg.z_hi,
        "Isolation Forest flag": fl,
        "Combined candidate rule (engine)": (np.abs(z) >= cfg.z_hi) | (fl & (np.abs(z) >= cfg.z_lo))}
    out = {"false_positive_rate_clean_test_points": {k: float(v.mean()) for k, v in methods(z0, fl0).items()},
           "n_clean_points": int(len(f)), "runtime_us_per_row_batch": {"xgboost": t_x * 1e6, "isolation_forest": t_if * 1e6}}
    rec = []
    for direction, name in [(1, "spike (depth up)"), (-1, "drop (depth down)")]:
        mag = rng.uniform(1, 15, len(f))
        depth = f["depth_bgl"].to_numpy() + direction * mag
        ok = (depth >= -0.4) & (depth <= 99)
        z, fl, _, _ = score(depth)
        for mname, hit in methods(z, fl).items():
            for lo, hi in [(1, 3), (3, 6), (6, 10), (10, 15)]:
                m = ok & (mag >= lo) & (mag < hi)
                rec.append(dict(kind=name, method=mname, magnitude_m=f"{lo}-{hi}", recall=float(hit[m].mean()), n=int(m.sum())))
    out["recall_by_magnitude"] = rec
    # single-reading live latency (what the dashboard actually pays)
    x1 = X[:1]; t0 = time.perf_counter()
    for _ in range(200): models.booster.inplace_predict(x1)
    out["runtime_us_per_row_single_xgb"] = (time.perf_counter() - t0) / 200 * 1e6
    xi = if_features(np.array([f["depth_bgl"].iloc[0]]), W[:1], st("diff_scale")[:1], st("med")[:1], st("iqr")[:1])
    t0 = time.perf_counter()
    for _ in range(50): models.iso.decision_function(xi)
    out["runtime_us_per_row_single_if"] = (time.perf_counter() - t0) / 50 * 1e6
    return out


def clean_run(models, clean, valid, every=6, seed=0):
    """Run the live engine over untouched real TEST data of every `every`-th station; count alerts."""
    peer = peer_rates(valid)
    stations = sorted(valid["station"].unique())[::every]
    cnt, n = {}, 0
    for s in stations:
        g = clean[(clean.station == s) & (clean.ts >= C.VAL_END)][["ts", "raw"]]
        if len(g) < 100: continue
        sim = Simulator(models, g, s, peer=peer); sim.tick(len(g)); n += len(g)
        for a in sim.alerts.items: cnt[a["kind"]] = cnt.get(a["kind"], 0) + 1
    return {"stations": len(stations), "readings": n, "alerts_by_kind": cnt,
            "per_1000_readings": {k: round(v / n * 1000, 2) for k, v in cnt.items()}}


def run_all(n_trials=15):
    models = Models()
    clean = joblib.load(C.ARTIFACT_DIR / "clean.joblib")
    valid = clean[clean.valid].reset_index(drop=True)
    res = {"seed": C.SEED, "test_period": f">= {C.VAL_END}", "note": "Synthetic results demonstrate behaviour under controlled injections, not real-world accuracy."}
    res["point_level"] = point_level(models, valid)
    vt = valid[valid.ts >= C.VAL_END]
    suite = S.run_suite(models, vt, n_trials=n_trials)
    suite.to_csv(C.ARTIFACT_DIR / "event_suite_trials.csv", index=False)
    res["event_suite"] = {k: {"trials": int(len(g)), "correct": float(g.detected_correctly.mean()),
                              "false_crisis": float(g.false_crisis.mean()), "naive_false_crisis": float(g.naive_false_crisis.mean())}
                          for k, g in suite.groupby("scenario")}
    res["clean_real_test_run"] = clean_run(models, clean, valid)
    json.dump(res, open(C.ARTIFACT_DIR / "eval_metrics.json", "w"), indent=1, default=float)
    return res
