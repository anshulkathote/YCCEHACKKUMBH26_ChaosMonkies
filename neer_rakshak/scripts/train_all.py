"""Train both models and write all artifacts. Usage: python scripts/train_all.py [csv]"""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd, joblib
from jalnetra import config as C
from jalnetra.data_ingestion import load_raw
from jalnetra.preprocessing import preprocess, split_masks, station_thresholds
from jalnetra.features import build_windows
from jalnetra.train_xgb import train_xgb, metrics, make_xgb_frame
from jalnetra.train_iforest import train_iforest

csv = sys.argv[1] if len(sys.argv) > 1 else C.DEFAULT_CSV
C.ARTIFACT_DIR.mkdir(exist_ok=True)
t0 = time.time()
raw = load_raw(csv)
clean, rep = preprocess(raw)
print("preprocess:", rep)
joblib.dump(clean, C.ARTIFACT_DIR / "clean.joblib", compress=3)          # raw preserved inside (column raw)

valid = clean[clean["valid"]].reset_index(drop=True)
tr, va, te = split_masks(valid["ts"])
print("split sizes train/val/test:", int(tr.sum()), int(va.sum()), int(te.sum()))

# ---- station statistics from TRAIN period only -------------------------------------------------
stats = {}
for s, g in valid[tr].groupby("station"):
    d = g["depth_bgl"]
    dd = d.diff().dropna()
    mad = 1.4826 * np.median(np.abs(dd - np.median(dd))) if len(dd) > 20 else 0.05
    q1, med, q3 = np.percentile(d, [25, 50, 75])
    stats[s] = dict(med=float(med), iqr=float(max(q3 - q1, 0.5)), diff_scale=float(max(mad, 0.02)),
                    sigma_res=0.15, thresholds=station_thresholds(d))
default = {k: float(np.median([v[k] for v in stats.values()])) for k in ["med", "iqr", "diff_scale", "sigma_res"]}
default["thresholds"] = {"critical": None, "high": None}

frame = build_windows(valid)
model, sets = train_xgb(frame, stats, default, (tr, va, te))
print("XGB best iteration:", model.best_iteration)

# ---- per-station residual scale calibrated on VALIDATION residuals --------------------------------
X, y, f = sets["val"]
res = (f["depth_bgl"] - f["L1"]).to_numpy() - model.predict(X)
for s, idx in f.reset_index(drop=True).groupby("station").indices.items():
    r = res[idx]
    if len(r) >= 30:
        stats.setdefault(s, dict(default))["sigma_res"] = float(max(1.4826 * np.median(np.abs(r - np.median(r))), 0.05))
default["sigma_res"] = float(np.median([v["sigma_res"] for v in stats.values()]))

xm, resid = metrics(model, sets)
iso, if_thr = train_iforest(frame, stats, default, tr)
print("IF threshold:", if_thr)
model.get_booster().save_model(str(C.ARTIFACT_DIR / "xgb_model.json"))
joblib.dump(iso, C.ARTIFACT_DIR / "iforest.joblib", compress=3)
joblib.dump(dict(stats=stats, default=default, if_threshold=if_thr, train_end=C.TRAIN_END, val_end=C.VAL_END,
                 seed=C.SEED, xgb_features=list(model.feature_names_in_) if hasattr(model, "feature_names_in_") else None),
            C.ARTIFACT_DIR / "meta.joblib")

hist = {k: np.histogram(np.clip(v, -3, 3), bins=60, range=(-3, 3))[0].tolist() for k, v in resid.items()}
q = {k: np.quantile(v, [.001, .01, .05, .25, .5, .75, .95, .99, .999]).tolist() for k, v in resid.items()}
json.dump(dict(preprocess=rep, xgb=xm, residual_hist=hist, residual_quantiles=q, split=dict(train_end=C.TRAIN_END, val_end=C.VAL_END),
               n_stations=len(stats), train_seconds=round(time.time() - t0, 1)),
          open(C.ARTIFACT_DIR / "train_metrics.json", "w"), indent=1)
print(json.dumps(xm, indent=1)); print("done in", round(time.time() - t0), "s")
